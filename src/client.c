#include "client.h"
#include <arpa/inet.h>
#include <errno.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

static long long milliseconds(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

Client *client_open(const char *host, int port) {
    struct sockaddr_in address = {.sin_family = AF_INET, .sin_port = htons((uint16_t)port)};
    if (port < 1 || port > 65535 || inet_pton(AF_INET, host, &address.sin_addr) != 1) return NULL;
    Client *client = calloc(1, sizeof *client);
    if (!client) return NULL;
    struct timeval timeout = {.tv_sec = 5};   /* connect và send không treo quá 5 giây */
    client->fd = socket(AF_INET, SOCK_STREAM, 0);
    if (client->fd < 0 ||
        setsockopt(client->fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout) < 0 ||
        connect(client->fd, (struct sockaddr *)&address, sizeof address) < 0) {
        client_close(client);
        return NULL;
    }
    return client;
}

void client_close(Client *client) {
    if (!client) return;
    if (client->fd >= 0) close(client->fd);
    free(client);
}

void client_interrupt(Client *client) {
    /* shutdown giữ nguyên fd nhưng làm poll/recv đang chờ trả về ngay. */
    if (client) shutdown(client->fd, SHUT_RDWR);
}

int client_send(Client *client, json_object *message) {
    const char *body = json_object_to_json_string_ext(message, JSON_C_TO_STRING_PLAIN);
    size_t length = strlen(body), sent = 0;
    if (length > FRAME_MAX) return -1;
    unsigned char buffer[FRAME_MAX + 4];
    frame_header(buffer, (uint32_t)length);
    memcpy(buffer + 4, body, length);
    while (sent < length + 4) {   /* send có thể chỉ gửi được một phần */
        ssize_t n = send(client->fd, buffer + sent, length + 4 - sent, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return -1;
        sent += (size_t)n;
    }
    return 0;
}

int client_receive(Client *client, int timeout_ms, json_object **message) {
    long long deadline = milliseconds() + timeout_ms;
    *message = NULL;
    for (;;) {
        /* Đủ một khung trong bộ đệm thì tách ra, phần thừa để lần sau. */
        if (client->received >= 4) {
            uint32_t length = frame_length(client->input);
            if (!length || length > FRAME_MAX) return -1;
            if (client->received >= length + 4u) {
                *message = protocol_parse(client->input + 4, length);
                client->received -= length + 4u;
                memmove(client->input, client->input + length + 4, client->received);
                return *message ? 1 : -1;
            }
        }
        long long remaining = deadline - milliseconds();
        struct pollfd fd = {.fd = client->fd, .events = POLLIN};
        int ready = poll(&fd, 1, remaining > 0 ? (int)remaining : 0);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0) return ready;
        ssize_t n = recv(client->fd, client->input + client->received,
                         sizeof client->input - client->received, 0);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return -1;
        client->received += (size_t)n;
    }
}

json_object *client_request(Client *client, const char *command, json_object *payload,
                            ClientEvent callback, void *context) {
    char id[32];
    snprintf(id, sizeof id, "%lu", ++client->sequence);
    json_object *request = json_object_new_object();
    json_set_str(request, "type", command);
    json_set_str(request, "request_id", id);
    json_object_object_add(request, "payload", json_object_get(payload));
    int failed = client_send(client, request);
    json_object_put(request);
    if (failed) return NULL;

    long long deadline = milliseconds() + 30000, remaining;
    while ((remaining = deadline - milliseconds()) > 0) {
        json_object *reply;
        if (client_receive(client, (int)remaining, &reply) != 1) return NULL;
        if (!json_has(reply, "event")) {
            if (!strcmp(json_str(reply, "request_id"), id)) return reply;
            json_object_put(reply);
            return NULL;
        }
        if (callback) callback(reply, context);
        json_object_put(reply);
    }
    return NULL;
}

/* ---- Cho ctypes ---- */

static char *to_text(json_object *value) {
    return strdup(json_object_to_json_string_ext(value, JSON_C_TO_STRING_PLAIN));
}

typedef struct {
    ClientTextEvent callback;
    void *context;
} Forward;

static void forward_event(json_object *event, void *context) {
    Forward *f = context;
    char *json = to_text(event);
    if (json) f->callback(json, f->context);
    free(json);
}

char *client_request_text(Client *client, const char *command, const char *payload,
                          ClientTextEvent callback, void *context) {
    json_object *object = json_tokener_parse(payload);
    Forward f = {callback, context};
    json_object *reply = json_object_is_type(object, json_type_object)
        ? client_request(client, command, object, callback ? forward_event : NULL, &f) : NULL;
    char *json = reply ? to_text(reply) : NULL;
    json_object_put(object);
    json_object_put(reply);
    return json;
}

int client_receive_text(Client *client, int timeout_ms, char **json) {
    json_object *message;
    int rc = client_receive(client, timeout_ms, &message);
    *json = rc == 1 ? to_text(message) : NULL;
    json_object_put(message);
    return rc == 1 && !*json ? -1 : rc;
}

void client_free_text(char *json) {
    free(json);
}
