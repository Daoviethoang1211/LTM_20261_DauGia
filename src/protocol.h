/* Phần dùng chung của server và client: khung TCP và JSON.
 * Một khung = 4 byte độ dài (big-endian) + JSON UTF-8. Xem docs/protocol.md. */
#ifndef PROTOCOL_H
#define PROTOCOL_H
#include <json-c/json.h>
#include <stddef.h>
#include <stdint.h>

#define FRAME_MAX 65536u

uint32_t frame_length(const unsigned char *header);
/* Gửi một khung. 0 = đã gửi hết. message vẫn thuộc về người gọi. */
int frame_send(int fd, json_object *message);

/* Trả NULL nếu không phải một JSON object hợp lệ. */
json_object *protocol_parse(const unsigned char *body, size_t length);
/* id được mượn (tăng tham chiếu), data được nhận luôn. */
json_object *protocol_success(json_object *id, json_object *data);
json_object *protocol_error(json_object *id, const char *code);

/* Đọc, ghi nhanh một trường của JSON object. */
int json_has(json_object *object, const char *key);              /* có trường này, kể cả giá trị null */
json_object *json_get(json_object *object, const char *key);      /* NULL nếu không có */
long long json_int(json_object *object, const char *key);         /* 0 nếu không có */
const char *json_str(json_object *object, const char *key);       /* "" nếu không có */
void json_set_int(json_object *object, const char *key, long long value);
void json_set_str(json_object *object, const char *key, const char *value);
#endif
