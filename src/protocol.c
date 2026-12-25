#include "protocol.h"
#include <arpa/inet.h>
#include <string.h>
#include <sys/socket.h>

uint32_t frame_length(const unsigned char *header) {
    uint32_t n;
    memcpy(&n, header, sizeof n);
    return ntohl(n);
}

int frame_send(int fd, json_object *message) {
    const char *body = json_object_to_json_string_ext(message, JSON_C_TO_STRING_PLAIN);
    size_t length = strlen(body);
    if (length > FRAME_MAX) return -1;
    unsigned char frame[FRAME_MAX + 4];
    uint32_t header = htonl((uint32_t)length);
    memcpy(frame, &header, 4);
    memcpy(frame + 4, body, length);
    /* Socket chặn: send chờ đến khi gửi hết. Gửi được ít hơn nghĩa là đã quá SO_SNDTIMEO,
     * coi như kết nối hỏng (không gửi lại, để một người đọc chậm không giữ server lâu). */
    return send(fd, frame, length + 4, MSG_NOSIGNAL) == (ssize_t)(length + 4) ? 0 : -1;
}

int json_has(json_object *object, const char *key) {
    return json_object_object_get_ex(object, key, NULL);
}

json_object *json_get(json_object *object, const char *key) {
    json_object *value = NULL;
    json_object_object_get_ex(object, key, &value);
    return value;
}

long long json_int(json_object *object, const char *key) {
    return json_object_get_int64(json_get(object, key));
}

const char *json_str(json_object *object, const char *key) {
    const char *s = json_object_get_string(json_get(object, key));
    return s ? s : "";
}

void json_set_int(json_object *object, const char *key, long long value) {
    json_object_object_add(object, key, json_object_new_int64(value));
}

void json_set_str(json_object *object, const char *key, const char *value) {
    json_object_object_add(object, key, json_object_new_string(value));
}

static json_object *reply_new(json_object *id, int ok) {
    json_object *reply = json_object_new_object();
    json_object_object_add(reply, "request_id", json_object_get(id));
    json_object_object_add(reply, "ok", json_object_new_boolean(ok));
    return reply;
}

json_object *protocol_success(json_object *id, json_object *data) {
    json_object *reply = reply_new(id, 1);
    json_object_object_add(reply, "data", data);
    return reply;
}

json_object *protocol_error(json_object *id, const char *code) {
    json_object *reply = reply_new(id, 0);
    json_set_str(reply, "error_code", code);
    return reply;
}

/* Đúng một JSON object, phía sau chỉ được có khoảng trắng. */
json_object *protocol_parse(const unsigned char *body, size_t length) {
    if (!length || length > FRAME_MAX) return NULL;
    json_tokener *tokener = json_tokener_new();
    if (!tokener) return NULL;
    json_tokener_set_flags(tokener, JSON_TOKENER_VALIDATE_UTF8);
    json_object *value = json_tokener_parse_ex(tokener, (const char *)body, (int)length);
    int ok = json_tokener_get_error(tokener) == json_tokener_success &&
             json_tokener_get_parse_end(tokener) == length;
    json_tokener_free(tokener);
    if (ok && json_object_is_type(value, json_type_object)) return value;
    json_object_put(value);
    return NULL;
}
