/* Khai báo chung của server.
 *   server.c  socket, poll, khung TCP
 *   app.c     nhận lệnh, kiểm tra, tài khoản
 *   room.c    phòng, vật phẩm, tìm kiếm, lịch sử
 *   auction.c đồng hồ, đặt giá, mua ngay
 *   db.c      SQLite
 * Server chỉ có một luồng nên các biến dùng chung là biến toàn cục. */
#ifndef SERVER_H
#define SERVER_H
#include <sqlite3.h>
#include "protocol.h"

#define CLIENT_MAX 64
#define ITEM_MAX 30
#define PRICE_MAX 1000000000000000LL
/* Tên người dẫn đầu và người thắng gửi kèm vật phẩm (truy vấn đặt bí danh items là i). */
#define ITEM_NAMES \
    "(SELECT username FROM users WHERE id=i.leader_user_id) AS leader_username," \
    "(SELECT username FROM users WHERE id=i.winner_user_id) AS winner_username"

/* Trạng thái đăng nhập của một kết nối. */
typedef struct {
    int connected;
    long long user_id, room_id;   /* 0 = chưa đăng nhập / chưa vào phòng */
    char username[33];
} Session;

extern Session sessions[CLIENT_MAX];
extern sqlite3 *db;

/* server.c: xếp message vào hàng gửi của một kết nối (nhận luôn message). */
void server_send(int slot, json_object *message);

/* db.c. format: mỗi ký tự là một tham số, 's' = chuỗi, 'i' = long long. */
long long db_open(const char *path);   /* số lần server đã khởi động, -1 nếu lỗi */
int db_run(const char *sql, const char *format, ...);                /* 0 = thành công */
json_object *db_rows(const char *sql, const char *format, ...);      /* mảng dòng, NULL nếu lỗi */
json_object *db_one(const char *sql, const char *format, ...);       /* dòng đầu, NULL nếu không có */
int db_begin(void);
int db_end(int failed);   /* COMMIT nếu failed == 0, ngược lại ROLLBACK. Trả 0 khi đã commit. */

/* app.c */
int app_init(long long server_starts);
void app_connect(int slot);
void app_disconnect(int slot);
json_object *app_handle(int slot, const unsigned char *body, size_t length);

/* Đọc tham số của client: NULL hoặc -1 nếu thiếu, sai kiểu, ngoài khoảng. */
const char *arg_text(json_object *in, const char *key, size_t minimum, size_t maximum);
long long arg_number(json_object *in, const char *key, long long minimum, long long maximum);

/* Mỗi lệnh trả NULL nếu thành công (dữ liệu trả về đặt vào *out), ngược lại trả mã lỗi. */
typedef const char *Command(Session *s, json_object *in, json_object **out);

/* room.c */
Command room_create, room_list, room_detail, room_join, room_leave, room_publish;
Command item_list, item_create, item_update, item_delete, item_reorder;
Command item_search, history_get;
void leave_room(Session *s);

/* auction.c */
Command bid, buy_now;
void auction_init(void);
long long now_ms(void);
int auction_tick(void);          /* mở, cảnh báo, kết thúc vật phẩm đã đến giờ */
int auction_timeout(void);       /* số ms poll được phép ngủ */
void auction_reschedule(void);   /* gọi khi lịch đấu giá thay đổi */
int auction_join(long long room_id, long long user_id);   /* ghi nhận người tham gia phiên đang mở */
#endif
