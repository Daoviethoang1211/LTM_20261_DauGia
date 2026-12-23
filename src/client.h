/* Thư viện client viết bằng C: socket, khung TCP, request_id.
 * Menu CLI (menu.c) và GUI PyQt5 (gui/bridge.py, qua ctypes) cùng dùng. */
#ifndef CLIENT_H
#define CLIENT_H
#include "protocol.h"

typedef struct {
    int fd;
    unsigned long sequence;   /* request_id kế tiếp */
    size_t received;
    unsigned char input[FRAME_MAX + 4];
} Client;

typedef void (*ClientEvent)(json_object *event, void *context);
typedef void (*ClientTextEvent)(const char *json, void *context);

Client *client_open(const char *host, int port);   /* NULL nếu không kết nối được */
void client_close(Client *client);
/* Đánh thức request/receive đang chờ. Là hàm duy nhất được gọi từ luồng khác. */
void client_interrupt(Client *client);

int client_send(Client *client, json_object *message);   /* 0 = đã gửi hết */
/* 1: có message (người gọi giải phóng), 0: hết giờ chờ, -1: mất kết nối. */
int client_receive(Client *client, int timeout_ms, json_object **message);
/* Gửi lệnh và chờ đúng phản hồi của nó; sự kiện đến trước được chuyển cho callback.
 * payload được mượn. NULL nếu mất kết nối hoặc quá 30 giây. */
json_object *client_request(Client *client, const char *command, json_object *payload,
                            ClientEvent callback, void *context);

/* Bản dùng chuỗi JSON cho ctypes. Chuỗi trả về giải phóng bằng client_free_text. */
char *client_request_text(Client *client, const char *command, const char *payload,
                          ClientTextEvent callback, void *context);
int client_receive_text(Client *client, int timeout_ms, char **json);
void client_free_text(char *json);
#endif
