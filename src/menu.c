/* Menu dòng lệnh. Mỗi mục menu là một dòng trong bảng ACTIONS: số chọn, lệnh gửi
 * lên server, khi nào được dùng và những gì cần hỏi người dùng. */
#include "client.h"
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    Client *client;
    long long user_id, selected_room, joined_room;
    int owner, draft, lost;
} Menu;

static volatile sig_atomic_t interrupted;

static void on_signal(int sig) {
    (void)sig;
    interrupted = 1;
}

/* ---- In kết quả ---- */

static void format_time(long long seconds, const char *format, char *out, size_t size) {
    time_t value = (time_t)seconds;
    struct tm local;
    if (!localtime_r(&value, &local) || !strftime(out, size, format, &local)) snprintf(out, size, "-");
}

/* Trạng thái đấu giá của một vật phẩm. now = 0 thì không in thời gian còn lại. */
static void print_auction(json_object *item, long long now) {
    const char *status = json_str(item, "status");
    if (!strcmp(status, "LIVE")) {
        long long deadline = json_int(item, "deadline_ms");
        char end[48];
        format_time((deadline + 999) / 1000, "%H:%M:%S %Z", end, sizeof end);
        printf("    Giá hiện tại: %lld VND", json_int(item, "current_price_vnd"));
        if (json_get(item, "leader_user_id"))
            printf(" | dẫn đầu #%lld", json_int(item, "leader_user_id"));
        if (now) printf(" | còn %lld giây", deadline > now ? (deadline - now + 999) / 1000 : 0);
        printf(" | kết thúc %s\n", end);
    } else if (!strcmp(status, "SOLD")) {
        printf("    Đã bán cho #%lld với giá %lld VND (%s)\n", json_int(item, "winner_user_id"),
               json_int(item, "final_price_vnd"), json_str(item, "finish_method"));
    } else if (!strcmp(status, "UNSOLD")) {
        puts("    Hết giờ, không có người đặt giá.");
    }
}

/* Sự kiện server tự gửi tới (người vào phòng, giá mới, sắp hết giờ...). */
static void print_event(json_object *event, void *context) {
    (void)context;
    const char *name = json_str(event, "event");
    printf("\n[Thông báo] %s — phòng %lld (version %lld)", name,
           json_int(event, "room_id"), json_int(event, "version"));
    if (json_get(event, "item_id")) {
        printf(" | #%lld %s\n", json_int(event, "item_id"), json_str(event, "title"));
        if (!strcmp(name, "TIME_WARNING")) puts("    Sắp hết giờ! Còn tối đa 30 giây.");
        if (json_int(event, "extended")) puts("    Đặt lại thời gian còn 30 giây.");
        print_auction(event, json_int(event, "server_time_ms"));
    } else {
        printf(" | %s\n", json_str(event, "username"));
    }
    fflush(stdout);
}

static void print_items(json_object *items, long long now) {
    puts("Vật phẩm (thời gian bắt đầu là dự kiến):");
    for (size_t i = 0; i < json_object_array_length(items); i++) {
        json_object *item = json_object_array_get_idx(items, i);
        if (json_get(item, "room_name"))   /* kết quả tìm kiếm có kèm phòng */
            printf("[%zu] Phòng #%lld · %s\n", i + 1, json_int(item, "room_id"),
                   json_str(item, "room_name"));
        char start[64];
        format_time(json_int(item, "planned_start_at"), "%Y-%m-%d %H:%M:%S %Z", start, sizeof start);
        printf("  #%lld [thứ tự %lld] %s | %s\n", json_int(item, "id"),
               json_int(item, "queue_position"), json_str(item, "title"), json_str(item, "status"));
        printf("    Khởi điểm: %lld VND; mua ngay: %lld VND; %s; %lld giây\n    %s\n",
               json_int(item, "starting_price_vnd"), json_int(item, "buy_now_price_vnd"), start,
               json_int(item, "duration_sec"), json_str(item, "description"));
        print_auction(item, now);
    }
}

/* In phản hồi của một lệnh và nhớ lại đang đăng nhập, xem phòng, ở phòng nào. */
static void handle_reply(Menu *menu, const char *command, json_object *reply) {
    if (!json_int(reply, "ok")) {
        printf("Thất bại: %s\n", json_str(reply, "error_code"));
        return;
    }
    puts("Thành công.");
    json_object *data = json_get(reply, "data");
    json_object *room = !strcmp(command, "ROOM_CREATE") ? data : json_get(data, "room");
    json_object *rooms = json_get(data, "rooms"), *items = json_get(data, "items");
    json_object *members = json_get(data, "members");

    if (!strcmp(command, "REGISTER"))
        printf("ID tài khoản: %lld. Hãy đăng nhập.\n", json_int(data, "user_id"));
    if (!strcmp(command, "LOGIN")) menu->user_id = json_int(data, "user_id");
    if (!strcmp(command, "LOGOUT")) {
        menu->user_id = menu->selected_room = menu->joined_room = 0;
        menu->owner = menu->draft = 0;
    }
    if (!strcmp(command, "ROOM_LEAVE")) menu->joined_room = 0;
    if (room) {
        menu->selected_room = json_int(room, "id");
        menu->owner = json_int(room, "owner_user_id") == menu->user_id;
        menu->draft = !strcmp(json_str(room, "status"), "DRAFT");
        if (!strcmp(command, "ROOM_JOIN")) menu->joined_room = menu->selected_room;
        printf("Phòng #%lld: %s | %s | người tổ chức #%lld\n%s\n", menu->selected_room,
               json_str(room, "name"), json_str(room, "status"),
               json_int(room, "owner_user_id"), json_str(room, "description"));
    }
    if (rooms) {
        for (size_t i = 0; i < json_object_array_length(rooms); i++) {
            json_object *r = json_object_array_get_idx(rooms, i);
            printf("  #%lld | %s | %s | người tổ chức #%lld\n", json_int(r, "id"),
                   json_str(r, "name"), json_str(r, "status"), json_int(r, "owner_user_id"));
        }
        if (json_get(data, "next_offset"))
            printf("Trang tiếp theo: offset %lld\n", json_int(data, "next_offset"));
    }
    if (items) print_items(items, json_int(data, "server_time_ms"));
    if (members) {
        puts("Thành viên hiện tại:");
        for (size_t i = 0; i < json_object_array_length(members); i++) {
            json_object *m = json_object_array_get_idx(members, i);
            printf("  #%lld %s\n", json_int(m, "user_id"), json_str(m, "username"));
        }
    }
    if (json_get(data, "item_id")) printf("ID vật phẩm: %lld\n", json_int(data, "item_id"));
}

/* ---- Nhập liệu ---- */

/* In mọi sự kiện đã tới. Trả -1 nếu mất kết nối. */
static int show_events(Menu *menu) {
    json_object *event;
    int rc;
    while ((rc = client_receive(menu->client, 0, &event)) == 1) {
        print_event(event, NULL);
        json_object_put(event);
    }
    if (rc < 0) menu->lost = 1;
    return rc;
}

static int read_line(char *buffer, size_t size) {
    if (!fgets(buffer, (int)size, stdin)) return 0;
    size_t length = strlen(buffer);
    if (length && buffer[length - 1] != '\n' && !feof(stdin)) {
        for (int c = getchar(); c != '\n' && c != EOF; c = getchar()) {}
        fprintf(stderr, "Dữ liệu quá dài, vui lòng nhập lại.\n");
        return 0;
    }
    buffer[strcspn(buffer, "\r\n")] = '\0';
    return 1;
}

/* Hỏi một dòng. Trong lúc chờ gõ vẫn nhận và in sự kiện từ server (poll cả hai). */
static int input(Menu *menu, const char *prompt, char *buffer, size_t size, int secret) {
    printf("%s", prompt);
    fflush(stdout);
    struct termios original;
    int hide = secret && tcgetattr(STDIN_FILENO, &original) == 0;   /* chỉ khi là terminal */
    if (hide) {
        struct termios hidden = original;
        hidden.c_lflag &= (tcflag_t)~ECHO;
        tcsetattr(STDIN_FILENO, TCSANOW, &hidden);
    }
    int ok = 0;
    while (!interrupted && show_events(menu) >= 0) {
        struct pollfd fds[2] = {{.fd = STDIN_FILENO, .events = POLLIN},
                                {.fd = menu->client->fd, .events = POLLIN}};
        int ready = poll(fds, 2, -1);
        if (ready < 0 && errno != EINTR) break;
        if (ready > 0 && fds[0].revents) {
            ok = read_line(buffer, size);
            break;
        }
    }
    if (hide) {
        tcsetattr(STDIN_FILENO, TCSANOW, &original);
        putchar('\n');
    }
    return ok;
}

static int parse_number(const char *text, long long *value) {
    char *end;
    errno = 0;
    *value = strtoll(text, &end, 10);
    return !errno && end != text && !*end;
}

/* "YYYY-MM-DD HH:MM[:SS]" theo giờ máy đang chạy. */
static int parse_time(const char *text, long long *seconds) {
    struct tm tm = {0};
    char extra;
    size_t length = strlen(text);
    int fields = sscanf(text, "%4d-%2d-%2d %2d:%2d:%2d%c", &tm.tm_year, &tm.tm_mon, &tm.tm_mday,
                        &tm.tm_hour, &tm.tm_min, &tm.tm_sec, &extra);
    if (!(length == 16 && fields == 5) && !(length == 19 && fields == 6)) return 0;
    tm.tm_year -= 1900;
    tm.tm_mon -= 1;
    tm.tm_isdst = -1;
    struct tm real = tm;
    time_t value = mktime(&real);
    *seconds = (long long)value;
    /* mktime tự dồn ngày sai (30/02 thành 02/03), nên đổi khác là không hợp lệ. */
    return value != -1 && real.tm_year == tm.tm_year && real.tm_mon == tm.tm_mon &&
           real.tm_mday == tm.tm_mday && real.tm_hour == tm.tm_hour && real.tm_min == tm.tm_min &&
           real.tm_sec == tm.tm_sec;
}

typedef struct {
    char type;   /* t: chữ, p: mật khẩu, n: số, d: thời gian, o: thời gian bỏ trống được,
                    l: danh sách số, c: xác nhận y/n */
    const char *name, *prompt;
} Field;

/* Hỏi một trường và ghi vào payload. Trả 0 nếu phải hủy lệnh. */
static int ask(Menu *menu, json_object *payload, const Field *field) {
    char text[1024];
    long long number;
    if (!input(menu, field->prompt, text, sizeof text, field->type == 'p')) return 0;
    switch (field->type) {
    case 't':
    case 'p':
        json_set_str(payload, field->name, text);
        memset(text, 0, sizeof text);
        return 1;
    case 'n':
        if (!parse_number(text, &number)) break;
        json_set_int(payload, field->name, number);
        return 1;
    case 'o':
        if (!*text) return 1;
        /* fall through */
    case 'd':
        if (!parse_time(text, &number)) {
            puts("Thời gian không hợp lệ.");
            return 0;
        }
        json_set_int(payload, field->name, number);
        return 1;
    case 'l': {
        json_object *list = json_object_new_array();
        json_object_object_add(payload, field->name, list);
        for (char *word = strtok(text, " "); word; word = strtok(NULL, " ")) {
            if (!parse_number(word, &number)) {
                puts("Cần nhập số nguyên.");
                return 0;
            }
            json_object_array_add(list, json_object_new_int64(number));
        }
        return 1;
    }
    default:   /* 'c' */
        return !strcmp(text, "y");
    }
    puts("Cần nhập số nguyên.");
    return 0;
}

/* Hỏi lần lượt các trường; danh sách kết thúc bằng một phần tử rỗng. */
static int ask_all(Menu *menu, json_object *payload, const Field *fields) {
    for (; fields && fields->type; fields++)
        if (!ask(menu, payload, fields)) return 0;
    return 1;
}

/* Gửi lệnh, chờ phản hồi. NULL nghĩa là mất kết nối. */
static json_object *call(Menu *menu, const char *command, json_object *payload) {
    json_object *reply = client_request(menu->client, command, payload, print_event, NULL);
    if (!reply) menu->lost = 1;
    return reply;
}

/* ---- Tìm kiếm (17) và lịch sử (18): xem theo trang ---- */

static void print_history(json_object *data) {
    static const char *outcomes[][2] = {
        {"BOUGHT", "Mua ngay"}, {"WON", "Thắng"}, {"LOST", "Thua"}, {"LIVE", "Đang đấu"}};
    json_object *s = json_get(data, "summary"), *rows = json_get(data, "history");
    printf("Đã tham gia: %lld | Đang đấu: %lld | Thắng: %lld | Thua: %lld\n",
           json_int(s, "total"), json_int(s, "live"), json_int(s, "won"), json_int(s, "lost"));
    printf("Mua ngay: %lld | Chỉ xem: %lld | Lượt đặt giá: %lld\n",
           json_int(s, "bought"), json_int(s, "viewed"), json_int(s, "bids"));
    for (size_t i = 0; i < json_object_array_length(rows); i++) {
        json_object *row = json_object_array_get_idx(rows, i);
        const char *label = "Chỉ xem";
        for (size_t k = 0; k < 4; k++)
            if (!strcmp(json_str(row, "outcome"), outcomes[k][0])) label = outcomes[k][1];
        long long finished = json_int(row, "finished_at_ms");
        char when[64];
        format_time((finished ? finished : json_int(row, "started_at_ms")) / 1000,
                    "%Y-%m-%d %H:%M:%S %Z", when, sizeof when);
        printf("[%zu] %s | Phòng #%lld %s | #%lld %s | %s\n", i + 1, label,
               json_int(row, "room_id"), json_str(row, "room_name"),
               json_int(row, "item_id"), json_str(row, "title"), when);
        if (json_int(row, "bid_count"))
            printf("    Bạn đặt %lld lượt, cao nhất %lld VND\n", json_int(row, "bid_count"),
                   json_int(row, "my_highest_vnd"));
        print_auction(row, json_int(data, "server_time_ms"));
    }
}

static void print_bids(json_object *bids, long long item_id) {
    printf("Các lần bạn đặt giá cho vật phẩm #%lld\n", item_id);
    for (size_t i = 0; i < json_object_array_length(bids); i++) {
        json_object *bid = json_object_array_get_idx(bids, i);
        char when[64];
        format_time(json_int(bid, "created_at_ms") / 1000, "%Y-%m-%d %H:%M:%S %Z", when, sizeof when);
        printf("    %s | %lld VND\n", when, json_int(bid, "amount_vnd"));
    }
}

/* search = 1: tìm vật phẩm. search = 0: lịch sử, hoặc các lần đặt giá nếu có item_id. */
static void browse(Menu *menu, int search, long long item_id) {
    static const Field FILTERS[] = {{'t', "query", "Từ khóa: "},
                                    {'o', "from_at", "Từ (bao gồm): "},
                                    {'o', "to_at", "Đến (không bao gồm): "},
                                    {0, NULL, NULL}};
    const char *command = search ? "ITEM_SEARCH" : "HISTORY_GET";
    const char *key = search ? "items" : item_id ? "bids" : "history";
    json_object *payload = json_object_new_object(), *reply = NULL;
    long long offset = 0;

    if (search) {
        puts("Tìm theo tên, mô tả và giờ mở dự kiến. Nhấn Enter để bỏ qua từng bộ lọc.");
        puts("Giờ máy WSL, định dạng YYYY-MM-DD HH:MM[:SS].");
        if (!ask_all(menu, payload, FILTERS)) goto done;
    } else if (item_id) {
        json_set_int(payload, "item_id", item_id);
    }
    for (;;) {
        json_set_int(payload, "offset", offset);
        json_object_put(reply);
        if (!(reply = call(menu, command, payload))) break;
        json_object *data = json_get(reply, "data"), *rows = json_get(data, key);
        if (!rows) {   /* server báo lỗi */
            handle_reply(menu, command, reply);
            break;
        }
        size_t count = json_object_array_length(rows);
        int more = json_get(data, "next_offset") != NULL;
        if (item_id) print_bids(rows, item_id);
        else if (!search) print_history(data);
        else if (count) print_items(rows, json_int(data, "server_time_ms"));
        if (!count) puts("Không có kết quả.");
        if (!count || (item_id && !more)) break;

        if (!item_id)
            puts(search ? "Nhập số [dòng] để vào phòng." : "Nhập số [dòng] để xem các lần đặt giá.");
        char choice[32];
        long long index = 0;
        if (!input(menu, more ? "n. Trang sau | 0. Quay lại: " : "0. Quay lại: ",
                   choice, sizeof choice, 0) || !*choice || !strcmp(choice, "0"))
            break;
        if (more && !strcmp(choice, "n")) {
            offset = json_int(data, "next_offset");
            continue;
        }
        if (item_id || !parse_number(choice, &index) || index < 1 || index > (long long)count) {
            puts("Lựa chọn không hợp lệ.");
            continue;
        }
        json_object *row = json_object_array_get_idx(rows, (size_t)index - 1);
        if (search) {   /* vào phòng chứa vật phẩm vừa chọn */
            json_object *join = json_object_new_object();
            json_set_int(join, "room_id", json_int(row, "room_id"));
            json_object *joined = call(menu, "ROOM_JOIN", join);
            if (joined) handle_reply(menu, "ROOM_JOIN", joined);
            json_object_put(joined);
            json_object_put(join);
        } else {
            browse(menu, 0, json_int(row, "item_id"));
        }
        break;
    }
done:
    json_object_put(reply);
    json_object_put(payload);
}

/* ---- Bảng menu ---- */

static const Field ACCOUNT[] = {
    {'t', "username", "Tên đăng nhập (3–32 ký tự a-z, 0-9, _): "},
    {'p', "password", "Mật khẩu (8–128 byte): "}, {0, NULL, NULL}};
static const Field PASSWORDS[] = {
    {'p', "old_password", "Mật khẩu hiện tại: "},
    {'p', "new_password", "Mật khẩu mới: "}, {0, NULL, NULL}};
static const Field NEW_ROOM[] = {
    {'t', "name", "Tên phòng: "}, {'t', "description", "Mô tả: "}, {0, NULL, NULL}};
static const Field PAGE[] = {{'n', "offset", "Offset (trang đầu nhập 0): "}, {0, NULL, NULL}};
static const Field ROOM_ID[] = {{'n', "room_id", "ID phòng: "}, {0, NULL, NULL}};
/* Sửa vật phẩm dùng cả bảng; thêm mới thì bỏ dòng ID đầu tiên (ITEM + 1). */
static const Field ITEM[] = {
    {'n', "item_id", "ID vật phẩm: "},
    {'t', "title", "Tên vật phẩm: "},
    {'t', "description", "Mô tả: "},
    {'n', "starting_price_vnd", "Giá khởi điểm (VND): "},
    {'n', "buy_now_price_vnd", "Giá mua ngay (VND): "},
    {'d', "planned_start_at", "Bắt đầu dự kiến GIỜ MÁY WSL (YYYY-MM-DD HH:MM[:SS]): "},
    {'n', "duration_sec", "Thời lượng (30–86400 giây): "},
    {0, NULL, NULL}};
static const Field ITEM_ID[] = {{'n', "item_id", "ID vật phẩm: "}, {0, NULL, NULL}};
static const Field ORDER[] = {
    {'l', "item_ids", "Toàn bộ ID theo thứ tự mới, cách nhau bằng dấu cách: "}, {0, NULL, NULL}};
static const Field BID[] = {
    {'n', "item_id", "ID vật phẩm trong phòng đang tham gia: "},
    {'n', "amount_vnd", "Giá đặt (VND): "}, {0, NULL, NULL}};
static const Field BUY[] = {
    {'n', "item_id", "ID vật phẩm trong phòng đang tham gia: "},
    {'c', NULL, "Mua ngay theo giá niêm yết? (y/n): "}, {0, NULL, NULL}};

/* Khi nào mục menu dùng được. DRAFT và JOINED tự thêm room_id vào payload. */
enum { GUEST, USER, DRAFT, JOINED };

static const struct {
    const char *key, *command;
    int need;
    const Field *fields;
} ACTIONS[] = {
    {"1", "REGISTER", GUEST, ACCOUNT},
    {"2", "LOGIN", GUEST, ACCOUNT},
    {"1", "LOGOUT", USER, NULL},
    {"2", "PASSWORD_CHANGE", USER, PASSWORDS},
    {"3", "ROOM_CREATE", USER, NEW_ROOM},
    {"4", "ROOM_LIST", USER, PAGE},
    {"5", "ROOM_DETAIL", USER, ROOM_ID},
    {"6", "ROOM_JOIN", USER, ROOM_ID},
    {"7", "ROOM_LEAVE", USER, NULL},
    {"8", "ITEM_CREATE", DRAFT, ITEM + 1},
    {"9", "ITEM_UPDATE", DRAFT, ITEM},
    {"10", "ITEM_DELETE", DRAFT, ITEM_ID},
    {"11", "ITEM_REORDER", DRAFT, ORDER},
    {"12", "ROOM_PUBLISH", DRAFT, NULL},
    {"13", "ROOM_SNAPSHOT", USER, ROOM_ID},
    {"14", "ITEM_LIST", USER, ROOM_ID},
    {"15", "BID", JOINED, BID},
    {"16", "BUY_NOW", JOINED, BUY},
};

static int allowed(const Menu *menu, int need) {
    if (need == GUEST) return !menu->user_id;
    if (!menu->user_id) return 0;
    if (need == DRAFT) return menu->owner && menu->draft;
    if (need == JOINED) return menu->joined_room != 0;
    return 1;
}

static void print_menu(const Menu *menu) {
    printf("\nTài khoản #%lld | đang xem phòng #%lld | tham gia phòng #%lld\n",
           menu->user_id, menu->selected_room, menu->joined_room);
    if (!menu->user_id) {
        puts("1. Đăng ký   2. Đăng nhập   0. Thoát");
        return;
    }
    puts("1. Đăng xuất  2. Đổi mật khẩu  3. Tạo phòng nháp  4. Danh sách phòng\n"
         "5. Xem/chọn phòng  6. Vào phòng  7. Rời phòng  13. Snapshot  14. Xem vật phẩm");
    if (allowed(menu, DRAFT))
        puts("Danh mục phòng nháp đang chọn: 8. Thêm  9. Sửa  10. Xóa  11. Sắp thứ tự  12. Công bố");
    if (menu->joined_room) printf("Phòng #%lld: 15. Đặt giá  16. Mua ngay\n", menu->joined_room);
    puts("17. Tìm vật phẩm  18. Lịch sử và thống kê cá nhân\n0. Thoát");
}

/* Thực hiện một lựa chọn trong bảng ACTIONS. */
static void run_choice(Menu *menu, const char *choice) {
    for (size_t i = 0; i < sizeof ACTIONS / sizeof *ACTIONS; i++) {
        if (strcmp(choice, ACTIONS[i].key) || !allowed(menu, ACTIONS[i].need)) continue;
        json_object *payload = json_object_new_object();
        if (ACTIONS[i].need == DRAFT) json_set_int(payload, "room_id", menu->selected_room);
        if (ACTIONS[i].need == JOINED) json_set_int(payload, "room_id", menu->joined_room);
        if (ask_all(menu, payload, ACTIONS[i].fields)) {
            json_object *reply = call(menu, ACTIONS[i].command, payload);
            if (reply) handle_reply(menu, ACTIONS[i].command, reply);
            json_object_put(reply);
        }
        json_object_put(payload);
        return;
    }
    puts("Lựa chọn không hợp lệ.");
}

static int run_menu(Menu *menu) {
    setvbuf(stdin, NULL, _IONBF, 0);   /* để poll thấy đúng dữ liệu chưa đọc */
    puts("ĐẤU GIÁ — PHASE 4 | Bước giá tối thiểu 10.000 VND");
    while (!interrupted && !menu->lost) {
        char choice[32];
        print_menu(menu);
        if (!input(menu, "Chọn: ", choice, sizeof choice, 0) || !strcmp(choice, "0")) break;
        if (menu->user_id && (!strcmp(choice, "17") || !strcmp(choice, "18")))
            browse(menu, !strcmp(choice, "17"), 0);
        else
            run_choice(menu, choice);
    }
    if (menu->lost)
        fprintf(stderr, "Mất kết nối hoặc hết thời gian chờ. Hãy mở lại client và đăng nhập.\n");
    return menu->lost;
}

/* Gửi đúng một message JSON rồi in phản hồi (dùng để thử nghiệm và cho test). */
static int run_once(Client *client, const char *json) {
    json_object *request = protocol_parse((const unsigned char *)json, strlen(json)), *reply = NULL;
    int ok = request && client_send(client, request) == 0 &&
             client_receive(client, 30000, &reply) == 1;
    if (ok) puts(json_object_to_json_string_ext(reply, JSON_C_TO_STRING_PLAIN));
    else fprintf(stderr, "Invalid JSON, connection or frame transfer failed\n");
    json_object_put(request);
    json_object_put(reply);
    return !ok;
}

int main(int argc, char **argv) {
    if (argc != 3 && argc != 4) {
        fprintf(stderr, "usage: %s HOST_IPV4 PORT ['JSON']\nOmit JSON for interactive menu.\n", argv[0]);
        return 1;
    }
    long long port;
    if (!parse_number(argv[2], &port) || port < 1 || port > 65535) return 1;
    struct sigaction action = {.sa_handler = on_signal};   /* không SA_RESTART: poll bị ngắt */
    sigemptyset(&action.sa_mask);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGTERM, &action, NULL);

    Menu menu = {.client = client_open(argv[1], (int)port)};
    if (!menu.client) {
        perror("connect");
        return 1;
    }
    int result = argc == 3 ? run_menu(&menu) : run_once(menu.client, argv[3]);
    client_close(menu.client);
    return result;
}
