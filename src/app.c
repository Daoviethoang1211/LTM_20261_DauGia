/* Nhận một request, kiểm tra, gọi hàm xử lý, ghi log. Kèm các lệnh tài khoản. */
#include "server.h"
#include <sodium.h>
#include <stdio.h>
#include <string.h>

Session sessions[CLIENT_MAX];
static long long starts;

const char *arg_text(json_object *in, const char *key, size_t minimum, size_t maximum) {
    json_object *value = json_get(in, key);
    if (!json_object_is_type(value, json_type_string)) return NULL;
    const char *s = json_object_get_string(value);
    size_t length = (size_t)json_object_get_string_len(value);
    if (length < minimum || length > maximum || strlen(s) != length) return NULL;
    /* Không nhận ký tự điều khiển: chúng có thể làm hỏng terminal hoặc log. */
    for (size_t i = 0; i < length; i++)
        if ((unsigned char)s[i] < 32 || s[i] == 127) return NULL;
    return s;
}

long long arg_number(json_object *in, const char *key, long long minimum, long long maximum) {
    json_object *value = json_get(in, key);
    if (!json_object_is_type(value, json_type_int)) return -1;
    long long n = json_object_get_int64(value);
    return n >= minimum && n <= maximum ? n : -1;
}

/* ---- Tài khoản. Mật khẩu băm bằng Argon2id (libsodium). ----
 * Băm mất khoảng 0,1 giây và server chờ xong mới xử lý việc khác. */

static int hash_password(const char *password, char hash[crypto_pwhash_STRBYTES]) {
    return crypto_pwhash_str_alg(hash, password, strlen(password), crypto_pwhash_OPSLIMIT_INTERACTIVE,
                                 crypto_pwhash_MEMLIMIT_INTERACTIVE, crypto_pwhash_ALG_ARGON2ID13);
}

static int password_matches(json_object *user, const char *password) {
    return crypto_pwhash_str_verify(json_str(user, "password_hash"), password, strlen(password)) == 0;
}

static const char *valid_username(json_object *in) {
    const char *name = arg_text(in, "username", 3, 32);
    return name && strspn(name, "abcdefghijklmnopqrstuvwxyz0123456789_") == strlen(name) ? name : NULL;
}

static const char *account_register(Session *s, json_object *in, json_object **out) {
    if (s->user_id) return "ALREADY_AUTHENTICATED";
    const char *username = valid_username(in), *password = arg_text(in, "password", 8, 128);
    if (!username || !password) return "INVALID_REQUEST";
    char hash[crypto_pwhash_STRBYTES];
    if (hash_password(password, hash)) return "INTERNAL_ERROR";
    if (db_run("INSERT INTO users(username,password_hash) VALUES(?,?)", "ss", username, hash))
        return sqlite3_errcode(db) == SQLITE_CONSTRAINT ? "USERNAME_TAKEN" : "DATABASE_ERROR";
    *out = json_object_new_object();
    json_set_int(*out, "user_id", sqlite3_last_insert_rowid(db));
    return NULL;
}

static const char *account_login(Session *s, json_object *in, json_object **out) {
    if (s->user_id) return "ALREADY_AUTHENTICATED";
    const char *username = valid_username(in), *password = arg_text(in, "password", 8, 128);
    if (!username || !password) return "INVALID_REQUEST";
    json_object *user = db_one("SELECT id,password_hash FROM users WHERE username=?", "s", username);
    long long user_id = user && password_matches(user, password) ? json_int(user, "id") : 0;
    json_object_put(user);
    if (!user_id) return "INVALID_CREDENTIALS";
    /* Một tài khoản chỉ đăng nhập trên một kết nối. */
    for (int i = 0; i < CLIENT_MAX; i++)
        if (sessions[i].connected && sessions[i].user_id == user_id) return "ALREADY_LOGGED_IN";
    s->user_id = user_id;
    snprintf(s->username, sizeof s->username, "%s", username);
    *out = json_object_new_object();
    json_set_int(*out, "user_id", user_id);
    json_set_str(*out, "username", username);
    return NULL;
}

static const char *account_password(Session *s, json_object *in, json_object **out) {
    (void)out;
    const char *old_password = arg_text(in, "old_password", 8, 128);
    const char *new_password = arg_text(in, "new_password", 8, 128);
    if (!old_password || !new_password) return "INVALID_REQUEST";
    json_object *user = db_one("SELECT password_hash FROM users WHERE id=?", "i", s->user_id);
    int matches = user && password_matches(user, old_password);
    json_object_put(user);
    if (!matches) return "INVALID_CREDENTIALS";
    char hash[crypto_pwhash_STRBYTES];
    if (hash_password(new_password, hash)) return "INTERNAL_ERROR";
    return db_run("UPDATE users SET password_hash=? WHERE id=?", "si", hash, s->user_id) ? "DATABASE_ERROR" : NULL;
}

static const char *account_logout(Session *s, json_object *in, json_object **out) {
    (void)in;
    (void)out;
    leave_room(s);
    s->user_id = 0;
    s->username[0] = '\0';
    return NULL;
}

/* ---- Bảng lệnh ---- */

static const struct {
    const char *name;
    Command *run;
    int need_login;
} COMMANDS[] = {
    {"REGISTER", account_register, 0},
    {"LOGIN", account_login, 0},
    {"PASSWORD_CHANGE", account_password, 1},
    {"LOGOUT", account_logout, 1},
    {"ROOM_CREATE", room_create, 1},
    {"ROOM_LIST", room_list, 1},
    {"ROOM_DETAIL", room_detail, 1},
    {"ROOM_SNAPSHOT", room_detail, 1},
    {"ROOM_JOIN", room_join, 1},
    {"ROOM_LEAVE", room_leave, 1},
    {"ROOM_PUBLISH", room_publish, 1},
    {"ITEM_LIST", item_list, 1},
    {"ITEM_CREATE", item_create, 1},
    {"ITEM_UPDATE", item_update, 1},
    {"ITEM_DELETE", item_delete, 1},
    {"ITEM_REORDER", item_reorder, 1},
    {"ITEM_SEARCH", item_search, 1},
    {"HISTORY_GET", history_get, 1},
    {"BID", bid, 1},
    {"BUY_NOW", buy_now, 1},
};

int app_init(long long server_starts) {
    starts = server_starts;
    auction_init();
    return sodium_init() < 0 ? -1 : 0;
}

void app_connect(int slot) {
    memset(&sessions[slot], 0, sizeof sessions[slot]);
    sessions[slot].connected = 1;
}

void app_disconnect(int slot) {
    Session *s = &sessions[slot];
    /* Dòng "disconnect" của socket chỉ có fd; dòng này cho biết ai rời phòng nào. */
    if (s->user_id)
        fprintf(stderr, "time_ms=%lld event=session_closed slot=%d user_id=%lld room_id=%lld\n",
                now_ms(), slot, s->user_id, s->room_id);
    leave_room(s);
    memset(s, 0, sizeof *s);
}

/* Một dòng log cho mỗi lệnh. Không ghi mật khẩu, tên vật phẩm hay mô tả. */
static void log_command(int slot, const char *command, json_object *in, const char *error,
                        json_object *out, long long user_before, long long room_before) {
    const Session *s = &sessions[slot];
    int order = !strcmp(command, "BID") || !strcmp(command, "BUY_NOW");
    long long user = s->user_id ? s->user_id : user_before;
    long long room = !order && json_has(in, "room_id") ? json_int(in, "room_id") : room_before;
    long long item = json_int(in, "item_id"), amount = 0;
    if (!error && !strcmp(command, "REGISTER")) user = json_int(out, "user_id");
    if (!strcmp(command, "ROOM_CREATE")) room = error ? 0 : json_int(out, "id");
    if (!error && !strcmp(command, "ITEM_CREATE")) item = json_int(out, "item_id");
    if (!error && order) amount = json_int(out, !strcmp(command, "BID") ? "current_price_vnd" : "final_price_vnd");
    fprintf(stderr, "time_ms=%lld event=command command=%s slot=%d user_id=%lld room_id=%lld "
            "item_id=%lld result=%s amount_vnd=%lld\n", now_ms(), command, slot, user,
            room > 0 ? room : 0, item > 0 ? item : 0, error ? error : "OK", amount);
}

/* PING: lệnh kiểm tra kết nối, không cần đăng nhập. */
static json_object *pong(json_object *id, json_object *payload) {
    json_object *data = json_object_new_object();
    json_set_str(data, "message", "PONG");
    json_object_object_add(data, "echo", json_object_get(payload));
    json_set_int(data, "server_start_count", starts);
    return protocol_success(id, data);
}

/* Chuỗi không chứa byte 0 ở giữa. */
static int plain_string(json_object *value) {
    return json_object_is_type(value, json_type_string) &&
           strlen(json_object_get_string(value)) == (size_t)json_object_get_string_len(value);
}

static json_object *dispatch(int slot, json_object *request) {
    /* Khung request: {"type": ..., "request_id": ..., "payload": {...}} */
    json_object *id = json_get(request, "request_id"), *type = json_get(request, "type");
    json_object *payload = json_get(request, "payload");
    if (!plain_string(id) || json_object_get_string_len(id) < 1 || json_object_get_string_len(id) > 128)
        return protocol_error(NULL, "INVALID_REQUEST");
    if (!plain_string(type) || !json_object_is_type(payload, json_type_object))
        return protocol_error(id, "INVALID_REQUEST");

    const char *command = json_object_get_string(type);
    if (!strcmp(command, "PING")) return pong(id, payload);
    size_t i = 0, count = sizeof COMMANDS / sizeof *COMMANDS;
    while (i < count && strcmp(command, COMMANDS[i].name)) i++;
    if (i == count) return protocol_error(id, "UNKNOWN_COMMAND");

    Session *s = &sessions[slot];
    long long user_before = s->user_id, room_before = s->room_id;
    json_object *out = NULL;
    const char *error = NULL;
    if (COMMANDS[i].need_login && !s->user_id) error = "AUTH_REQUIRED";
    else if (COMMANDS[i].need_login && auction_tick() < 0) error = "DATABASE_ERROR";
    else error = COMMANDS[i].run(s, payload, &out);

    if (error && !strcmp(error, "DATABASE_ERROR")) fprintf(stderr, "event=database_error\n");
    log_command(slot, command, payload, error, out, user_before, room_before);
    if (error) {
        json_object_put(out);
        return protocol_error(id, error);
    }
    return protocol_success(id, out ? out : json_object_new_object());
}

json_object *app_handle(int slot, const unsigned char *body, size_t length) {
    json_object *request = protocol_parse(body, length);
    if (!request) return protocol_error(NULL, "INVALID_JSON");
    json_object *reply = dispatch(slot, request);
    json_object_put(request);
    return reply;
}
