/* Server TCP một luồng: poll() trên socket non-blocking, tối đa 64 client.
 * Mỗi client có bộ đệm nhận (ghép khung) và bộ đệm gửi (gửi dần khi socket sẵn sàng).
 * Client đứng quá 10 giây khi đang dở việc bị ngắt. */
#include "server.h"
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define OUTPUT_MAX (4 * (FRAME_MAX + 4))
#define IDLE_TIMEOUT_SEC 10

typedef struct {
    int fd;          /* -1 = chỗ trống */
    int draining;    /* gửi nốt rồi đóng */
    int failed;      /* đóng ở vòng lặp kế tiếp */
    size_t received, queued;
    unsigned char input[FRAME_MAX + 4], output[OUTPUT_MAX];
    double progress; /* lần cuối có tiến triển */
} Client;

static Client clients[CLIENT_MAX];
static volatile sig_atomic_t stopped;

static void stop_server(int signal_number) {
    (void)signal_number;
    stopped = 1;
}

static double seconds(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static void log_event(const char *event, int fd) {
    time_t t = time(NULL);
    struct tm utc;
    char stamp[32];
    gmtime_r(&t, &utc);
    strftime(stamp, sizeof stamp, "%Y-%m-%dT%H:%M:%SZ", &utc);
    fprintf(stderr, "%s event=%s fd=%d\n", stamp, event, fd);
}

static int set_nonblocking(int fd) {
    int flags = fcntl(fd, F_GETFL);
    return flags < 0 ? -1 : fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

static int would_block(void) {
    return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR;
}

static void disconnect(int slot) {
    Client *c = &clients[slot];
    log_event("disconnect", c->fd);
    close(c->fd);
    c->fd = -1;
    app_disconnect(slot);
}

/* Đóng khung message vào bộ đệm gửi. Trả -1 nếu client đọc quá chậm làm đầy bộ đệm. */
static int enqueue(Client *c, json_object *message) {
    const char *body = json_object_to_json_string_ext(message, JSON_C_TO_STRING_PLAIN);
    size_t length = strlen(body);
    if (length > FRAME_MAX) {   /* quá một khung: trả lỗi thay cho nội dung */
        json_object *error = protocol_error(json_get(message, "request_id"), "RESPONSE_TOO_LARGE");
        json_object_put(message);
        message = error;
        body = json_object_to_json_string_ext(message, JSON_C_TO_STRING_PLAIN);
        length = strlen(body);
    }
    if (c->queued + length + 4 > OUTPUT_MAX) {
        json_object_put(message);
        log_event("slow_client", c->fd);
        return -1;
    }
    if (!c->queued) c->progress = seconds();
    frame_header(c->output + c->queued, (uint32_t)length);
    memcpy(c->output + c->queued + 4, body, length);
    c->queued += length + 4;
    json_object_put(message);
    return 0;
}

void server_send(int slot, json_object *message) {
    if (clients[slot].fd < 0) json_object_put(message);
    else if (enqueue(&clients[slot], message) < 0) clients[slot].failed = 1;
}

/* Xử lý mọi khung đã nhận đủ; phần dở dang giữ lại cho lần recv sau. */
static int process_frames(int slot) {
    Client *c = &clients[slot];
    size_t used = 0;
    while (c->received - used >= 4) {
        uint32_t length = frame_length(c->input + used);
        if (!length || length > FRAME_MAX) {
            log_event("invalid_frame_size", c->fd);
            c->draining = 1;
            c->received = 0;
            return enqueue(c, protocol_error(NULL, "INVALID_FRAME_SIZE"));
        }
        if (c->received - used < length + 4u) break;
        json_object *reply = app_handle(slot, c->input + used + 4, length);
        log_event(json_object_get_boolean(json_get(reply, "ok")) ? "request_ok" : "request_rejected", c->fd);
        if (enqueue(c, reply) < 0) return -1;
        used += length + 4u;
    }
    c->received -= used;
    memmove(c->input, c->input + used, c->received);
    return 0;
}

static int receive(int slot) {
    Client *c = &clients[slot];
    ssize_t n = recv(c->fd, c->input + c->received, sizeof c->input - c->received, 0);
    if (n < 0) return would_block() ? 0 : -1;
    if (n == 0) {   /* client đóng chiều gửi: trả nốt phản hồi rồi mới đóng */
        log_event(c->received ? "truncated_frame" : "read_eof", c->fd);
        c->draining = 1;
        return c->queued ? 0 : -1;
    }
    c->received += (size_t)n;
    c->progress = seconds();
    return process_frames(slot);
}

static int flush_output(Client *c) {
    ssize_t n = send(c->fd, c->output, c->queued, MSG_NOSIGNAL);
    if (n < 0) return would_block() ? 0 : -1;
    if (n == 0) return -1;
    c->queued -= (size_t)n;
    memmove(c->output, c->output + n, c->queued);
    c->progress = seconds();
    return c->draining && !c->queued ? -1 : 0;
}

static void serve_client(int slot, short events) {
    Client *c = &clients[slot];
    if (c->fd < 0) return;
    int failed = c->failed || (events & (POLLERR | POLLNVAL));
    if (!failed && !c->draining && (events & (POLLIN | POLLHUP))) failed = receive(slot) < 0;
    if (!failed && (events & POLLOUT) && c->queued) failed = flush_output(c) < 0;
    if (!failed && (c->received || c->queued || c->draining) && seconds() - c->progress > IDLE_TIMEOUT_SEC) {
        log_event("io_timeout", c->fd);
        failed = 1;
    }
    if (failed) disconnect(slot);
}

static void accept_clients(int listener) {
    /* Giới hạn số lần accept mỗi vòng để client cũ vẫn được phục vụ. */
    for (int count = 0; count < CLIENT_MAX; count++) {
        int fd = accept(listener, NULL, NULL);
        if (fd < 0) {
            if (!would_block()) log_event("accept_error", listener);
            return;
        }
        int slot = 0;
        while (slot < CLIENT_MAX && clients[slot].fd >= 0) slot++;
        if (slot == CLIENT_MAX || set_nonblocking(fd) < 0) {
            log_event("connection_rejected", fd);
            close(fd);
            continue;
        }
        Client *c = &clients[slot];
        c->fd = fd;
        c->received = c->queued = 0;
        c->draining = c->failed = 0;
        c->progress = seconds();
        app_connect(slot);
        log_event("connect", fd);
    }
}

/* Mở socket lắng nghe và in "READY <cổng>". Cổng 0 = hệ điều hành chọn. */
static int listen_on(struct sockaddr_in address) {
    int listener = socket(AF_INET, SOCK_STREAM, 0), reuse = 1;
    if (listener < 0) return -1;
    setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof reuse);
    socklen_t size = sizeof address;
    if (set_nonblocking(listener) < 0 || bind(listener, (struct sockaddr *)&address, sizeof address) < 0 ||
        listen(listener, CLIENT_MAX) < 0 || getsockname(listener, (struct sockaddr *)&address, &size) < 0) {
        perror("listen");
        close(listener);
        return -1;
    }
    printf("READY %u\n", ntohs(address.sin_port));
    fflush(stdout);
    log_event("server_started", listener);
    return listener;
}

static int run(int listener) {
    while (!stopped) {
        int timer_failed = auction_tick() < 0;
        if (timer_failed) log_event("auction_timer_error", listener);

        struct pollfd fds[CLIENT_MAX + 1] = {{.fd = listener, .events = POLLIN}};
        for (int i = 0; i < CLIENT_MAX; i++) {
            fds[i + 1].fd = clients[i].fd;   /* poll bỏ qua fd âm */
            fds[i + 1].events = (short)((clients[i].draining ? 0 : POLLIN) | (clients[i].queued ? POLLOUT : 0));
        }
        if (poll(fds, CLIENT_MAX + 1, timer_failed ? 250 : auction_timeout()) < 0) {
            if (errno == EINTR) continue;
            perror("poll");
            return 1;
        }
        /* Phục vụ client cũ trước khi nhận client mới vào chỗ trống. */
        for (int i = 0; i < CLIENT_MAX; i++) serve_client(i, fds[i + 1].revents);
        if (fds[0].revents & POLLIN) accept_clients(listener);
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 4 && argc != 5) {
        fprintf(stderr, "usage: %s BIND_IPV4 PORT DB_PATH [LOG_PATH] (port 0 chooses a free port; "
                "without LOG_PATH the log goes to stderr)\n", argv[0]);
        return 1;
    }
    char *end;
    errno = 0;
    long port = strtol(argv[2], &end, 10);
    if (errno || end == argv[2] || *end || port < 0 || port > 65535) return 1;
    struct sockaddr_in address = {.sin_family = AF_INET, .sin_port = htons((uint16_t)port)};
    if (inet_pton(AF_INET, argv[1], &address.sin_addr) != 1) return 1;
    /* Có LOG_PATH: toàn bộ log (kể cả lỗi CSDL) ghi nối vào file đó. */
    if (argc == 5) {
        if (!freopen(argv[4], "a", stderr)) return 1;
        setvbuf(stderr, NULL, _IOLBF, 0);
    }
    signal(SIGINT, stop_server);
    signal(SIGTERM, stop_server);
    signal(SIGPIPE, SIG_IGN);

    long long starts = db_open(argv[3]);
    if (starts < 0) return 1;
    for (int i = 0; i < CLIENT_MAX; i++) clients[i].fd = -1;
    int result = 1;
    int listener = app_init(starts) ? -1 : listen_on(address);
    if (listener >= 0) {
        result = run(listener);
        for (int i = 0; i < CLIENT_MAX; i++)
            if (clients[i].fd >= 0) disconnect(i);
        close(listener);
    }
    sqlite3_close(db);
    return result;
}
