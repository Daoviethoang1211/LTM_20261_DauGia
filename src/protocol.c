#include "protocol.h"
#include <arpa/inet.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

uint32_t frame_length(const unsigned char *header) {
    uint32_t n;
    memcpy(&n, header, sizeof n);
    return ntohl(n);
}

void frame_header(unsigned char *header, uint32_t length) {
    uint32_t n = htonl(length);
    memcpy(header, &n, sizeof n);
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

/* Từ chối byte UTF-8 sai, mã viết dài hơn cần thiết và nửa cặp surrogate. */
static int valid_utf8(const unsigned char *s, size_t length) {
    size_t i = 0;
    while (i < length) {
        unsigned int first = s[i++], value;
        size_t extra;
        if (first < 0x80) continue;
        if (first >= 0xc2 && first <= 0xdf) extra = 1;
        else if (first >= 0xe0 && first <= 0xef) extra = 2;
        else if (first >= 0xf0 && first <= 0xf4) extra = 3;
        else return 0;
        if (length - i < extra) return 0;
        value = first & (0x3fu >> extra);
        for (size_t k = 0; k < extra; k++, i++) {
            if ((s[i] & 0xc0) != 0x80) return 0;
            value = value << 6 | (s[i] & 0x3fu);
        }
        if (extra == 2 && (value < 0x800 || (value >= 0xd800 && value <= 0xdfff))) return 0;
        if (extra == 3 && (value < 0x10000 || value > 0x10ffff)) return 0;
    }
    return 1;
}

/* JSON không có NaN/Infinity, nhưng số quá lớn (1e999) vẫn thành vô cực. */
static int finite_numbers(json_object *value) {
    if (json_object_is_type(value, json_type_double)) return isfinite(json_object_get_double(value));
    if (json_object_is_type(value, json_type_array)) {
        for (size_t i = 0; i < json_object_array_length(value); i++)
            if (!finite_numbers(json_object_array_get_idx(value, i))) return 0;
    } else if (json_object_is_type(value, json_type_object)) {
        json_object_object_foreach(value, key, member) {
            (void)key;
            if (!finite_numbers(member)) return 0;
        }
    }
    return 1;
}

/* Parse đúng một JSON, phía sau chỉ được có khoảng trắng. */
static json_object *parse_one(const char *text, size_t length, int flags) {
    json_tokener *tokener = json_tokener_new();
    if (!tokener) return NULL;
    json_tokener_set_flags(tokener, flags);
    json_object *value = json_tokener_parse_ex(tokener, text, (int)length);
    size_t end = json_tokener_get_parse_end(tokener);
    int ok = json_tokener_get_error(tokener) == json_tokener_success;
    while (end < length && text[end] && strchr(" \t\r\n", text[end])) end++;
    json_tokener_free(tokener);
    if (ok && end == length) return value;
    json_object_put(value);
    return NULL;
}

json_object *protocol_parse(const unsigned char *body, size_t length) {
    if (!length || length > FRAME_MAX || !valid_utf8(body, length)) return NULL;
    /* json-c 0.18 ở chế độ strict từ chối mọi byte ngoài ASCII. Vì vậy kiểm tra cú pháp
     * trên một bản sao đã thay các byte đó bằng 'x', đạt rồi mới parse bản gốc. */
    char *ascii = malloc(length);
    if (!ascii) return NULL;
    for (size_t i = 0; i < length; i++) ascii[i] = body[i] < 0x80 ? (char)body[i] : 'x';
    json_object *checked = parse_one(ascii, length, JSON_TOKENER_STRICT);
    free(ascii);
    if (!checked) return NULL;
    json_object_put(checked);
    json_object *value = parse_one((const char *)body, length, 0);
    if (json_object_is_type(value, json_type_object) && finite_numbers(value)) return value;
    json_object_put(value);
    return NULL;
}
