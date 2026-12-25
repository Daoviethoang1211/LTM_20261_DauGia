/* Phòng đấu giá, danh mục vật phẩm (hàng đợi), tìm kiếm và lịch sử cá nhân. */
#include "server.h"
#include <limits.h>
#include <string.h>

#define ROOMS_PER_PAGE 20
#define ROWS_PER_PAGE 10
#define ITEM_COLUMNS \
    "i.id,i.room_id,i.title,i.description,i.starting_price_vnd,i.buy_now_price_vnd,i.planned_start_at," \
    "i.duration_sec,i.queue_position,i.status,i.started_at_ms,i.deadline_ms,i.current_price_vnd," \
    "i.leader_user_id,i.winner_user_id,i.final_price_vnd,i.finish_method,i.finished_at_ms," ITEM_NAMES

/* ---- Hàm phụ ---- */

#define ROOM_SELECT "SELECT id,owner_user_id,(SELECT username FROM users WHERE id=owner_user_id) " \
                    "AS owner_username,name,description,status,version,published_at FROM rooms "

static json_object *room_row(long long room_id) {
    return db_one(ROOM_SELECT "WHERE id=?", "i", room_id);
}

static json_object *items_of(long long room_id) {
    return db_rows("SELECT " ITEM_COLUMNS " FROM items i WHERE i.room_id=? ORDER BY i.queue_position,i.id",
                   "i", room_id);
}

static json_object *members_of(long long room_id) {
    json_object *members = json_object_new_array();
    for (int i = 0; i < CLIENT_MAX; i++) {
        if (!sessions[i].user_id || sessions[i].room_id != room_id) continue;
        json_object *member = json_object_new_object();
        json_set_int(member, "user_id", sessions[i].user_id);
        json_set_str(member, "username", sessions[i].username);
        json_object_array_add(members, member);
    }
    return members;
}

/* Toàn bộ trạng thái của phòng: thông tin, vật phẩm, người đang online. */
static const char *snapshot(long long room_id, json_object **out) {
    json_object *room = room_row(room_id), *items = items_of(room_id);
    if (!room || !items) {
        json_object_put(room);
        json_object_put(items);
        return "DATABASE_ERROR";
    }
    *out = json_object_new_object();
    json_set_int(*out, "server_time_ms", now_ms());
    json_object_object_add(*out, "room", room);
    json_object_object_add(*out, "items", items);
    json_object_object_add(*out, "members", members_of(room_id));
    return NULL;
}

static int bump_version(long long room_id) {
    return db_run("UPDATE rooms SET version=version+1 WHERE id=?", "i", room_id);
}

/* Báo cho những người khác trong phòng. */
static void member_event(const Session *who, long long room_id, const char *event) {
    json_object *room = room_row(room_id);
    if (!room) return;
    for (int i = 0; i < CLIENT_MAX; i++) {
        if (&sessions[i] == who || !sessions[i].connected || sessions[i].room_id != room_id) continue;
        json_object *message = json_object_new_object();
        json_set_str(message, "event", event);
        json_set_int(message, "room_id", room_id);
        json_set_int(message, "version", json_int(room, "version"));
        json_set_int(message, "user_id", who->user_id);
        json_set_str(message, "username", who->username);
        server_send(i, message);
    }
    json_object_put(room);
}

void leave_room(Session *s) {
    long long room_id = s->room_id;
    if (!room_id) return;
    s->room_id = 0;
    if (bump_version(room_id) == 0) member_event(s, room_id, "MEMBER_LEFT");
}

/* Đọc payload.room_id và quyền của người gọi. Phòng nháp của người khác coi như không có. */
static const char *find_room(Session *s, json_object *in, long long *room_id, int *owner, int *draft) {
    *room_id = arg_number(in, "room_id", 1, LLONG_MAX);
    if (*room_id < 0) return "INVALID_REQUEST";
    json_object *room = room_row(*room_id);
    if (!room) return "NOT_FOUND";
    *owner = json_int(room, "owner_user_id") == s->user_id;
    *draft = !strcmp(json_str(room, "status"), "DRAFT");
    json_object_put(room);
    return *draft && !*owner ? "NOT_FOUND" : NULL;
}

/* Chỉ người tổ chức được sửa, và chỉ khi phòng còn nháp. */
static const char *find_own_draft(Session *s, json_object *in, long long *room_id) {
    int owner, draft;
    const char *error = find_room(s, in, room_id, &owner, &draft);
    if (error) return error;
    if (!owner) return "FORBIDDEN";
    return draft ? NULL : "ROOM_LOCKED";
}

/* ---- Phòng ---- */

const char *room_create(Session *s, json_object *in, json_object **out) {
    const char *name = arg_text(in, "name", 1, 120), *description = arg_text(in, "description", 0, 512);
    if (!name || !description) return "INVALID_REQUEST";
    if (db_run("INSERT INTO rooms(owner_user_id,name,description) VALUES(?,?,?)", "iss",
               s->user_id, name, description)) return "DATABASE_ERROR";
    *out = room_row(sqlite3_last_insert_rowid(db));
    return *out ? NULL : "DATABASE_ERROR";
}

const char *room_list(Session *s, json_object *in, json_object **out) {
    long long offset = json_has(in, "offset") ? arg_number(in, "offset", 0, 1000000) : 0;
    if (offset < 0) return "INVALID_REQUEST";
    json_object *rooms = db_rows(
        ROOM_SELECT "WHERE owner_user_id=? OR status<>'DRAFT' ORDER BY id LIMIT ? OFFSET ?",
        "iii", s->user_id, (long long)ROOMS_PER_PAGE, offset);
    if (!rooms) return "DATABASE_ERROR";
    int full = json_object_array_length(rooms) == ROOMS_PER_PAGE;
    *out = json_object_new_object();
    json_object_object_add(*out, "next_offset", full ? json_object_new_int64(offset + ROOMS_PER_PAGE) : NULL);
    json_object_object_add(*out, "rooms", rooms);
    return NULL;
}

const char *room_detail(Session *s, json_object *in, json_object **out) {
    long long room_id;
    int owner, draft;
    const char *error = find_room(s, in, &room_id, &owner, &draft);
    return error ? error : snapshot(room_id, out);
}

const char *room_join(Session *s, json_object *in, json_object **out) {
    long long room_id;
    int owner, draft;
    const char *error = find_room(s, in, &room_id, &owner, &draft);
    if (error) return error;
    if (s->room_id && s->room_id != room_id) return "ALREADY_IN_ROOM";   /* chỉ ở 1 phòng */
    if (!s->room_id) {
        if (db_begin()) return "DATABASE_ERROR";
        if (db_end(bump_version(room_id) || auction_join(room_id, s->user_id))) return "DATABASE_ERROR";
        s->room_id = room_id;
        member_event(s, room_id, "MEMBER_JOINED");
    }
    return snapshot(room_id, out);
}

const char *room_leave(Session *s, json_object *in, json_object **out) {
    (void)in;
    (void)out;
    leave_room(s);
    return NULL;
}

/* Công bố: phải có vật phẩm, giờ mở ở tương lai và không giảm theo thứ tự hàng đợi. */
const char *room_publish(Session *s, json_object *in, json_object **out) {
    long long room_id;
    const char *error = find_own_draft(s, in, &room_id);
    if (error) return error;
    json_object *items = items_of(room_id);
    if (!items) return "DATABASE_ERROR";
    long long now = now_ms() / 1000, previous = 0;
    size_t count = json_object_array_length(items);
    int valid = count > 0;
    for (size_t i = 0; i < count; i++) {
        long long start = json_int(json_object_array_get_idx(items, i), "planned_start_at");
        if (start <= now || start < previous) valid = 0;
        previous = start;
    }
    json_object_put(items);
    if (!valid) return "INVALID_CATALOG";
    if (db_run("UPDATE rooms SET status='PUBLISHED',published_at=?,version=version+1 WHERE id=?",
               "ii", now, room_id)) return "DATABASE_ERROR";
    auction_reschedule();
    return snapshot(room_id, out);
}

/* ---- Vật phẩm ---- */

const char *item_list(Session *s, json_object *in, json_object **out) {
    long long room_id;
    int owner, draft;
    const char *error = find_room(s, in, &room_id, &owner, &draft);
    if (error) return error;
    json_object *items = items_of(room_id);
    if (!items) return "DATABASE_ERROR";
    *out = json_object_new_object();
    json_object_object_add(*out, "items", items);
    json_set_int(*out, "server_time_ms", now_ms());
    return NULL;
}

static int item_exists(long long room_id, long long item_id) {
    json_object *row = db_one("SELECT id FROM items WHERE id=? AND room_id=?", "ii", item_id, room_id);
    json_object_put(row);
    return row != NULL;
}

typedef struct {
    const char *title, *description;
    long long starting_price, buy_now_price, planned_start, duration;
} ItemFields;

static int read_item(json_object *in, ItemFields *f) {
    f->title = arg_text(in, "title", 1, 120);
    f->description = arg_text(in, "description", 0, 512);
    f->starting_price = arg_number(in, "starting_price_vnd", 0, PRICE_MAX);
    f->buy_now_price = arg_number(in, "buy_now_price_vnd", 1, PRICE_MAX);
    f->planned_start = arg_number(in, "planned_start_at", 1, 253402300799LL);
    f->duration = arg_number(in, "duration_sec", 30, 86400);
    return f->title && f->description && f->starting_price >= 0 && f->buy_now_price > f->starting_price &&
           f->planned_start >= 0 && f->duration >= 0;
}

/* Vật phẩm mới được xếp vào cuối hàng đợi. */
const char *item_create(Session *s, json_object *in, json_object **out) {
    long long room_id;
    const char *error = find_own_draft(s, in, &room_id);
    if (error) return error;
    json_object *queue = db_one("SELECT count(*) AS count,coalesce(max(queue_position),0) AS last "
                                "FROM items WHERE room_id=?", "i", room_id);
    if (!queue) return "DATABASE_ERROR";
    long long count = json_int(queue, "count"), position = json_int(queue, "last") + 1;
    json_object_put(queue);
    if (count >= ITEM_MAX) return "CATALOG_FULL";
    ItemFields f;
    if (!read_item(in, &f)) return "INVALID_REQUEST";
    if (db_begin()) return "DATABASE_ERROR";
    int failed = db_run("INSERT INTO items(room_id,title,description,starting_price_vnd,buy_now_price_vnd,"
                        "planned_start_at,duration_sec,queue_position) VALUES(?,?,?,?,?,?,?,?)", "issiiiii",
                        room_id, f.title, f.description, f.starting_price, f.buy_now_price,
                        f.planned_start, f.duration, position);
    long long item_id = sqlite3_last_insert_rowid(db);
    if (db_end(failed || bump_version(room_id))) return "DATABASE_ERROR";
    *out = json_object_new_object();
    json_set_int(*out, "item_id", item_id);
    return NULL;
}

/* Phòng nháp của mình và payload.item_id thuộc phòng đó. */
static const char *find_own_item(Session *s, json_object *in, long long *room_id, long long *item_id) {
    const char *error = find_own_draft(s, in, room_id);
    if (error) return error;
    *item_id = arg_number(in, "item_id", 1, LLONG_MAX);
    if (*item_id < 0) return "INVALID_REQUEST";
    return item_exists(*room_id, *item_id) ? NULL : "NOT_FOUND";
}

const char *item_update(Session *s, json_object *in, json_object **out) {
    long long room_id, item_id;
    const char *error = find_own_item(s, in, &room_id, &item_id);
    if (error) return error;
    ItemFields f;
    if (!read_item(in, &f)) return "INVALID_REQUEST";
    if (db_begin()) return "DATABASE_ERROR";
    int failed = db_run("UPDATE items SET title=?,description=?,starting_price_vnd=?,buy_now_price_vnd=?,"
                        "planned_start_at=?,duration_sec=? WHERE id=?", "ssiiiii", f.title, f.description,
                        f.starting_price, f.buy_now_price, f.planned_start, f.duration, item_id);
    if (db_end(failed || bump_version(room_id))) return "DATABASE_ERROR";
    *out = json_object_new_object();
    json_set_int(*out, "item_id", item_id);
    return NULL;
}

const char *item_delete(Session *s, json_object *in, json_object **out) {
    (void)out;
    long long room_id, item_id;
    const char *error = find_own_item(s, in, &room_id, &item_id);
    if (error) return error;
    if (db_begin()) return "DATABASE_ERROR";
    int failed = db_run("DELETE FROM items WHERE id=?", "i", item_id);
    return db_end(failed || bump_version(room_id)) ? "DATABASE_ERROR" : NULL;
}

/* item_ids phải liệt kê mỗi vật phẩm của phòng đúng một lần. */
static int valid_order(long long room_id, json_object *ids) {
    json_object *row = db_one("SELECT count(*) AS count FROM items WHERE room_id=?", "i", room_id);
    long long count = row ? json_int(row, "count") : -1;
    json_object_put(row);
    if (!json_object_is_type(ids, json_type_array) || (long long)json_object_array_length(ids) != count) return 0;
    for (size_t i = 0; i < (size_t)count; i++) {
        json_object *id = json_object_array_get_idx(ids, i);
        if (!json_object_is_type(id, json_type_int) || !item_exists(room_id, json_object_get_int64(id))) return 0;
        for (size_t j = 0; j < i; j++)
            if (json_object_get_int64(json_object_array_get_idx(ids, j)) == json_object_get_int64(id)) return 0;
    }
    return 1;
}

const char *item_reorder(Session *s, json_object *in, json_object **out) {
    (void)out;
    long long room_id;
    const char *error = find_own_draft(s, in, &room_id);
    if (error) return error;
    json_object *ids = json_get(in, "item_ids");
    if (!valid_order(room_id, ids)) return "INVALID_REQUEST";
    if (db_begin()) return "DATABASE_ERROR";
    int failed = 0;
    for (size_t i = 0; i < json_object_array_length(ids) && !failed; i++)
        failed = db_run("UPDATE items SET queue_position=? WHERE id=?", "ii", (long long)i + 1,
                        (long long)json_object_get_int64(json_object_array_get_idx(ids, i)));
    return db_end(failed || bump_version(room_id)) ? "DATABASE_ERROR" : NULL;
}

/* ---- Tìm kiếm và lịch sử ---- */

/* Trường không gửi thì dùng giá trị mặc định; gửi sai thì -1. */
static long long optional(json_object *in, const char *key, long long fallback, long long maximum) {
    return json_has(in, key) ? arg_number(in, key, 0, maximum) : fallback;
}

/* rows đã lấy dư 1 dòng để biết còn trang sau hay không. */
static const char *page(json_object *rows, const char *key, long long offset, json_object **out) {
    if (!rows) return "DATABASE_ERROR";
    int more = json_object_array_length(rows) > ROWS_PER_PAGE;
    if (more) json_object_array_del_idx(rows, ROWS_PER_PAGE, 1);
    *out = json_object_new_object();
    json_object_object_add(*out, key, rows);
    json_object_object_add(*out, "next_offset", more ? json_object_new_int64(offset + ROWS_PER_PAGE) : NULL);
    json_set_int(*out, "server_time_ms", now_ms());
    return NULL;
}

/* Theo từ khóa và/hoặc khoảng giờ mở dự kiến [from_at, to_at). Đang đấu xếp trước. */
const char *item_search(Session *s, json_object *in, json_object **out) {
    (void)s;
    long long offset = optional(in, "offset", 0, 1000000000);
    long long from = optional(in, "from_at", 0, 253402300799LL);
    long long to = optional(in, "to_at", 253402300800LL, 253402300800LL);
    const char *query = json_has(in, "query") ? arg_text(in, "query", 0, 512) : "";
    if (offset < 0 || !query || from < 0 || from >= to) return "INVALID_REQUEST";
    json_object *rows = db_rows(
        "SELECT " ITEM_COLUMNS ",r.name AS room_name FROM items i JOIN rooms r ON r.id=i.room_id "
        "WHERE r.status<>'DRAFT' AND i.planned_start_at>=?1 AND i.planned_start_at<?2 "
        "AND (?3='' OR contains_text(i.title,?3) OR contains_text(i.description,?3)) "
        "ORDER BY CASE i.status WHEN 'LIVE' THEN 0 WHEN 'QUEUED' THEN 1 ELSE 2 END,"
        "i.planned_start_at,i.room_id,i.queue_position,i.id LIMIT ?4 OFFSET ?5",
        "iisii", from, to, query, (long long)ROWS_PER_PAGE + 1, offset);
    return page(rows, "items", offset, out);
}

/* results: mỗi phiên đã tham gia đúng một dòng, kèm kết quả đối với người hỏi (?1). */
#define HISTORY_CTE \
    "WITH mine AS (SELECT item_id,count(*) AS bid_count,max(amount_vnd) AS my_highest_vnd " \
    "  FROM bids WHERE user_id=?1 GROUP BY item_id), " \
    "results AS (SELECT p.item_id,coalesce(m.bid_count,0) AS bid_count,m.my_highest_vnd," \
    "  CASE WHEN i.status='LIVE' THEN 'LIVE' " \
    "       WHEN i.winner_user_id=?1 AND i.finish_method='BUY_NOW' THEN 'BOUGHT' " \
    "       WHEN i.winner_user_id=?1 THEN 'WON' " \
    "       WHEN m.bid_count>0 THEN 'LOST' ELSE 'VIEWED' END AS outcome " \
    "  FROM participations p JOIN items i ON i.id=p.item_id LEFT JOIN mine m ON m.item_id=i.id " \
    "  WHERE p.user_id=?1) "

/* Không có item_id: thống kê và danh sách phiên. Có item_id: các lần mình đặt giá. */
const char *history_get(Session *s, json_object *in, json_object **out) {
    long long offset = optional(in, "offset", 0, 1000000000);
    if (offset < 0) return "INVALID_REQUEST";
    if (json_has(in, "item_id")) {
        long long item_id = arg_number(in, "item_id", 1, LLONG_MAX);
        if (item_id < 0) return "INVALID_REQUEST";
        return page(db_rows("SELECT item_id,amount_vnd,created_at_ms FROM bids WHERE user_id=? AND item_id=? "
                            "ORDER BY id DESC LIMIT ? OFFSET ?", "iiii", s->user_id, item_id,
                            (long long)ROWS_PER_PAGE + 1, offset), "bids", offset, out);
    }
    json_object *summary = db_one(HISTORY_CTE
        "SELECT count(*) AS total,"
        "count(CASE WHEN outcome='LIVE' THEN 1 END) AS live,count(CASE WHEN outcome='WON' THEN 1 END) AS won,"
        "count(CASE WHEN outcome='LOST' THEN 1 END) AS lost,count(CASE WHEN outcome='BOUGHT' THEN 1 END) AS bought,"
        "count(CASE WHEN outcome='VIEWED' THEN 1 END) AS viewed,coalesce(sum(bid_count),0) AS bids FROM results",
        "i", s->user_id);
    if (!summary) return "DATABASE_ERROR";
    const char *error = page(db_rows(HISTORY_CTE
        "SELECT x.*,i.room_id,r.name AS room_name,i.title,i.status,i.started_at_ms,i.finished_at_ms,"
        "i.current_price_vnd,i.deadline_ms,i.leader_user_id,i.final_price_vnd,i.winner_user_id,i.finish_method "
        "FROM results x JOIN items i ON i.id=x.item_id JOIN rooms r ON r.id=i.room_id "
        "ORDER BY coalesce(i.finished_at_ms,i.started_at_ms) DESC,i.id DESC LIMIT ?2 OFFSET ?3",
        "iii", s->user_id, (long long)ROWS_PER_PAGE + 1, offset), "history", offset, out);
    if (error) json_object_put(summary);
    else json_object_object_add(*out, "summary", summary);
    return error;
}
