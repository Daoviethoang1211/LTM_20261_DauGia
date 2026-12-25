/* Server TCP một luồng: poll() chờ nhiều socket, tối đa 64 client.
 * Socket ở chế độ chặn: chỉ recv khi poll báo có dữ liệu, nên recv không phải chờ.
 * Phản hồi gửi thẳng; client không chịu đọc làm send chờ quá 1 giây thì bị ngắt. */
#include "server.h"
#include <arpa/inet.h>
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#define SEND_TIMEOUT_SEC 1

typedef struct {
    int fd;          /* -1 = chỗ trống */
    int failed;      /* đóng ở lượt phục vụ kế tiếp */
    size_t received;
    unsigned char input[FRAME_MAX + 4];
} Client;

static Client clients[CLIENT_MAX];
static volatile sig_atomic_t stopped;

static void stop_server(int signal_number) {
    (void)signal_number;
    stopped = 1;
}

static void log_event(const char *event, int fd) {
    time_t t = time(NULL);
    struct tm utc;
    char stamp[32];
    gmtime_r(&t, &utc);
    strftime(stamp, sizeof stamp, "%Y-%m-%dT%H:%M:%SZ", &utc);
    fprintf(stderr, "%s event=%s fd=%d\n", stamp, event, fd);
}

static void disconnect(int slot) {
    Client *c = &clients[slot];
    log_event("disconnect", c->fd);
    close(c->fd);
    c->fd = -1;
    app_disconnect(slot);
}

/* Không đóng kết nối ngay tại đây vì hàm được gọi giữa lúc đang xử lý một lệnh. */
void server_send(int slot, json_object *message) {
    Client *c = &clients[slot];
    if (c->fd >= 0 && !c->failed && frame_send(c->fd, message)) {
        log_event("slow_client", c->fd);
        c->failed = 1;
    }
    json_object_put(message);
}

/* Đã có một khung đủ (hoặc header sai) đang chờ xử lý. */
static int frame_ready(const Client *c) {
    if (c->fd < 0 || c->received < 4) return 0;
    uint32_t length = frame_length(c->input);
    return !length || length > FRAME_MAX || c->received >= length + 4u;
}

/* Mỗi vòng chỉ xử lý một khung của mỗi client: client gửi dồn nhiều lệnh (ví dụ REGISTER,
 * mỗi lệnh băm mật khẩu ~0,1 giây) không chặn người khác và đồng hồ phiên. */
static void process_frame(int slot) {
    Client *c = &clients[slot];
    uint32_t length = frame_length(c->input);
    if (!length || length > FRAME_MAX) {
        log_event("invalid_frame_size", c->fd);
        server_send(slot, protocol_error(NULL, "INVALID_FRAME_SIZE"));
        c->failed = 1;
        return;
    }
    json_object *reply = app_handle(slot, c->input + 4, length);
    log_event(json_object_get_boolean(json_get(reply, "ok")) ? "request_ok" : "request_rejected", c->fd);
    c->received -= length + 4u;
    memmove(c->input, c->input + length + 4u, c->received);
    server_send(slot, reply);
}

/* recv có thể trả về một phần khung hoặc nhiều khung: cứ nối vào bộ đệm. */
static void receive(Client *c) {
    ssize_t n = recv(c->fd, c->input + c->received, sizeof c->input - c->received, 0);
    if (n > 0) {
        c->received += (size_t)n;
        return;
    }
    if (n == 0) log_event(c->received ? "truncated_frame" : "read_eof", c->fd);
    c->failed = 1;
}

static void serve_client(int slot, short events) {
    Client *c = &clients[slot];
    if (c->fd < 0) return;
    if (!c->failed && !frame_ready(c) && events) receive(c);
    if (!c->failed && frame_ready(c)) process_frame(slot);
    if (c->failed) disconnect(slot);
}

static void accept_client(int listener) {
    int fd = accept(listener, NULL, NULL);
    if (fd < 0) {
        log_event("accept_error", listener);
        return;
    }
    int slot = 0;
    while (slot < CLIENT_MAX && clients[slot].fd >= 0) slot++;
    struct timeval timeout = {.tv_sec = SEND_TIMEOUT_SEC};
    if (slot == CLIENT_MAX || setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout) < 0) {
        log_event("connection_rejected", fd);
        close(fd);
        return;
    }
    clients[slot].fd = fd;
    clients[slot].failed = 0;
    clients[slot].received = 0;
    app_connect(slot);
    log_event("connect", fd);
}

/* Mở socket lắng nghe và in "READY <cổng>". Cổng 0 = hệ điều hành chọn. */
static int listen_on(struct sockaddr_in address) {
    int listener = socket(AF_INET, SOCK_STREAM, 0), reuse = 1;
    if (listener < 0) return -1;
    setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof reuse);
    socklen_t size = sizeof address;
    if (bind(listener, (struct sockaddr *)&address, sizeof address) < 0 || listen(listener, CLIENT_MAX) < 0 ||
        getsockname(listener, (struct sockaddr *)&address, &size) < 0) {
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
        int busy = 0;   /* còn khung chờ xử lý hoặc kết nối chờ đóng thì poll không được ngủ */
        for (int i = 0; i < CLIENT_MAX; i++) {
            int ready = frame_ready(&clients[i]);
            busy |= ready || (clients[i].fd >= 0 && clients[i].failed);
            fds[i + 1].fd = clients[i].fd;   /* poll bỏ qua fd âm */
            fds[i + 1].events = ready ? 0 : POLLIN;
        }
        if (poll(fds, CLIENT_MAX + 1, busy ? 0 : timer_failed ? 250 : auction_timeout()) < 0) {
            if (errno == EINTR) continue;
            perror("poll");
            return 1;
        }
        /* Phục vụ client cũ trước khi nhận client mới vào chỗ trống. */
        for (int i = 0; i < CLIENT_MAX; i++) serve_client(i, fds[i + 1].revents);
        if (fds[0].revents & POLLIN) accept_client(listener);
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

    if (db_open(argv[3])) return 1;
    for (int i = 0; i < CLIENT_MAX; i++) clients[i].fd = -1;
    int result = 1;
    int listener = app_init() ? -1 : listen_on(address);
    if (listener >= 0) {
        result = run(listener);
        for (int i = 0; i < CLIENT_MAX; i++)
            if (clients[i].fd >= 0) disconnect(i);
        close(listener);
    }
    sqlite3_close(db);
    return result;
}
