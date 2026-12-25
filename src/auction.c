/* Đấu giá: mỗi phòng đấu lần lượt từng vật phẩm theo hàng đợi.
 *   QUEUED --đến giờ--> LIVE --hết giờ--> SOLD / UNSOLD      (mua ngay --> SOLD)
 * Mọi thay đổi được commit vào CSDL trước khi báo cho client. */
#include "server.h"
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#define WARNING_MS 30000LL   /* cảnh báo và gia hạn trong 30 giây cuối */
#define MIN_STEP 10000LL     /* bước giá tối thiểu (VND) */

static long long clock_offset_ms;
static long long next_due_ms;   /* chưa đến mốc này thì không cần hỏi CSDL */

static long long clock_ms(clockid_t clock) {
    struct timespec ts;
    clock_gettime(clock, &ts);
    return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

void auction_init(void) {
    clock_offset_ms = clock_ms(CLOCK_REALTIME) - clock_ms(CLOCK_MONOTONIC);
    next_due_ms = 0;
}

/* Giờ thực, nhưng không nhảy khi ai đó chỉnh đồng hồ máy. */
long long now_ms(void) {
    return clock_offset_ms + clock_ms(CLOCK_MONOTONIC);
}

void auction_reschedule(void) {
    next_due_ms = 0;
}

int auction_timeout(void) {
    long long delay = next_due_ms - now_ms();
    return delay <= 0 ? 0 : delay < 250 ? (int)delay : 250;
}

int auction_join(long long room_id, long long user_id) {
    return db_run("INSERT OR IGNORE INTO participations(item_id,user_id) "
                  "SELECT i.id,? FROM items i JOIN rooms r ON i.room_id=r.id "
                  "WHERE i.room_id=? AND i.status='LIVE' AND r.owner_user_id<>?",
                  "iii", user_id, room_id, user_id);
}

/* Cập nhật phòng, đọc lại vật phẩm, COMMIT rồi gửi sự kiện cho cả phòng.
 * Trả sự kiện đã gửi; NULL nếu lỗi (người gọi phải rollback). */
static json_object *commit_and_notify(long long room_id, long long item_id, const char *name,
                                      long long now, int extended) {
    if (db_run("UPDATE rooms SET version=version+1, status=CASE "
               "WHEN NOT EXISTS(SELECT 1 FROM items WHERE room_id=rooms.id AND status IN ('LIVE','QUEUED')) "
               "THEN 'FINISHED' "
               "WHEN EXISTS(SELECT 1 FROM items WHERE room_id=rooms.id AND status='LIVE') THEN 'ACTIVE' "
               "ELSE status END WHERE id=?", "i", room_id)) return NULL;
    json_object *event = db_one(
        "SELECT i.room_id,i.id AS item_id,i.title,i.status,i.started_at_ms,i.deadline_ms,"
        "i.current_price_vnd,i.leader_user_id,i.winner_user_id,i.final_price_vnd,i.finish_method,"
        "i.finished_at_ms,r.version,r.status AS room_status," ITEM_NAMES " FROM items i JOIN rooms r ON i.room_id=r.id "
        "WHERE i.id=?", "i", item_id);
    if (!event || db_run("COMMIT", "")) {
        json_object_put(event);
        return NULL;
    }
    auction_reschedule();
    json_set_str(event, "event", name);
    json_set_int(event, "server_time_ms", now);
    json_object_object_add(event, "extended", json_object_new_boolean(extended));
    for (int i = 0; i < CLIENT_MAX; i++)
        if (sessions[i].connected && sessions[i].room_id == room_id) server_send(i, json_object_get(event));
    fprintf(stderr, "time_ms=%lld event=%s room_id=%lld item_id=%lld extended=%d "
            "winner_user_id=%lld final_price_vnd=%lld\n", now, name, room_id, item_id, extended,
            json_int(event, "winner_user_id"), json_int(event, "final_price_vnd"));
    return event;
}

/* Chốt kết quả. buyer = 0 nghĩa là hết giờ: người dẫn đầu (nếu có) thắng. */
static int finish_item(long long item_id, long long now, long long buyer) {
    int failed = buyer
        ? db_run("UPDATE items SET status='SOLD',winner_user_id=?,final_price_vnd=buy_now_price_vnd,"
                 "finish_method='BUY_NOW',finished_at_ms=? WHERE id=? AND status IN ('LIVE','QUEUED')",
                 "iii", buyer, now, item_id)
        : db_run("UPDATE items SET status=CASE WHEN leader_user_id IS NULL THEN 'UNSOLD' ELSE 'SOLD' END,"
                 "winner_user_id=leader_user_id,"
                 "final_price_vnd=CASE WHEN leader_user_id IS NOT NULL THEN current_price_vnd END,"
                 "finish_method='TIMEOUT',finished_at_ms=? "
                 "WHERE id=? AND status='LIVE' AND deadline_ms<=?", "iii", now, item_id, now);
    return failed || sqlite3_changes(db) != 1 ? -1 : 0;
}

/* Mở vật phẩm và ghi nhận những người đang ở trong phòng. */
static int start_item(long long room_id, long long item_id, long long now) {
    if (db_run("UPDATE items SET status='LIVE',current_price_vnd=starting_price_vnd,"
               "started_at_ms=?,deadline_ms=?+duration_sec*1000 WHERE id=? AND status='QUEUED'",
               "iii", now, now, item_id) || sqlite3_changes(db) != 1) return -1;
    for (int i = 0; i < CLIENT_MAX; i++)
        if (sessions[i].connected && sessions[i].room_id == room_id &&
            auction_join(room_id, sessions[i].user_id)) return -1;
    return 0;
}

/* Một việc đến giờ: mở, cảnh báo còn 30 giây, hoặc kết thúc. */
static int timer_step(long long room_id, long long item_id, long long now, int queued, long long deadline) {
    if (db_begin()) return -1;
    const char *name;
    int failed;
    if (queued) {
        name = "ITEM_STARTED";
        failed = start_item(room_id, item_id, now);
    } else if (now >= deadline) {
        name = "ITEM_FINISHED";
        failed = finish_item(item_id, now, 0);
    } else {
        name = "TIME_WARNING";
        failed = db_run("UPDATE items SET warned=1 WHERE id=? AND status='LIVE' AND warned=0", "i", item_id) ||
                 sqlite3_changes(db) != 1;
    }
    json_object *event = failed ? NULL : commit_and_notify(room_id, item_id, name, now, 0);
    if (!event) {
        db_end(1);
        return -1;
    }
    json_object_put(event);
    return 0;
}

/* Xử lý mọi mốc thời gian đã đến. Mỗi phòng chỉ xét vật phẩm đầu hàng đợi. */
int auction_tick(void) {
    long long now = now_ms();
    while (now >= next_due_ms) {
        json_object *rows = db_rows(
            "SELECT i.room_id,i.id,i.status='QUEUED' AS queued,i.deadline_ms,"
            "CASE WHEN i.status='QUEUED' THEN i.planned_start_at*1000 "
            "     WHEN i.warned THEN i.deadline_ms ELSE i.deadline_ms-? END AS due "
            "FROM rooms r JOIN items i ON i.id=("
            "  SELECT id FROM items WHERE room_id=r.id AND status IN ('LIVE','QUEUED') "
            "  ORDER BY queue_position,id LIMIT 1) "
            "WHERE r.status IN ('PUBLISHED','ACTIVE') ORDER BY due,i.id LIMIT 1", "i", WARNING_MS);
        if (!rows) return -1;
        json_object *next = json_object_array_get_idx(rows, 0);
        int failed = 0;
        if (!next) next_due_ms = LLONG_MAX;
        else if (json_int(next, "due") > now) next_due_ms = json_int(next, "due");
        else failed = timer_step(json_int(next, "room_id"), json_int(next, "id"), now,
                                 (int)json_int(next, "queued"), json_int(next, "deadline_ms"));
        json_object_put(rows);
        if (failed) return -1;
    }
    return 0;
}

/* Kiểm tra và ghi một lượt đặt giá hoặc mua ngay, chưa commit. */
static const char *apply_order(Session *s, long long item_id, long long amount, int buy,
                               long long now, int *extended) {
    json_object *item = db_one(
        "SELECT r.owner_user_id,i.status,i.deadline_ms,i.buy_now_price_vnd,"
        "coalesce(i.current_price_vnd,i.starting_price_vnd) AS price "
        "FROM items i JOIN rooms r ON r.id=i.room_id WHERE i.id=? AND r.id=? AND r.status<>'DRAFT'",
        "ii", item_id, s->room_id);
    if (!item) return "NOT_FOUND";
    long long owner = json_int(item, "owner_user_id"), price = json_int(item, "price");
    long long deadline = json_int(item, "deadline_ms"), buy_price = json_int(item, "buy_now_price_vnd");
    int live = !strcmp(json_str(item, "status"), "LIVE");
    int queued = !strcmp(json_str(item, "status"), "QUEUED");
    json_object_put(item);

    if (owner == s->user_id) return "FORBIDDEN";
    if ((!live && !queued) || (live && now >= deadline)) return "ITEM_FINISHED";
    if (buy) {   /* mua ngay được cả khi vật phẩm còn chờ trong hàng đợi */
        if (buy_price <= price) return "BUY_NOW_UNAVAILABLE";
        if (finish_item(item_id, now, s->user_id) ||
            db_run("INSERT OR IGNORE INTO participations(item_id,user_id) VALUES(?,?)", "ii",
                   item_id, s->user_id)) return "DATABASE_ERROR";
        return NULL;
    }
    if (!live) return "ITEM_NOT_LIVE";
    if (amount < price + MIN_STEP) return "BID_TOO_LOW";
    *extended = deadline - now <= WARNING_MS;
    if (*extended) deadline = now + WARNING_MS;   /* đặt lại còn 30 giây */
    if (db_run("INSERT INTO bids(item_id,user_id,amount_vnd,created_at_ms) VALUES(?,?,?,?)", "iiii",
               item_id, s->user_id, amount, now) ||
        db_run("UPDATE items SET current_price_vnd=?,leader_user_id=?,deadline_ms=? "
               "WHERE id=? AND status='LIVE'", "iiii", amount, s->user_id, deadline, item_id) ||
        sqlite3_changes(db) != 1) return "DATABASE_ERROR";
    return NULL;
}

static const char *order(Session *s, json_object *in, json_object **out, int buy) {
    if (!s->room_id || (json_has(in, "room_id") && arg_number(in, "room_id", 1, LLONG_MAX) != s->room_id))
        return "NOT_IN_ROOM";
    long long item_id = arg_number(in, "item_id", 1, LLONG_MAX);
    long long amount = buy ? 0 : arg_number(in, "amount_vnd", 0, PRICE_MAX);
    if (item_id < 0 || amount < 0) return "INVALID_REQUEST";

    if (db_begin()) return "DATABASE_ERROR";
    long long now = now_ms();
    int extended = 0;
    const char *error = apply_order(s, item_id, amount, buy, now, &extended);
    json_object *event = error ? NULL : commit_and_notify(s->room_id, item_id,
                                                          buy ? "ITEM_FINISHED" : "BID_ACCEPTED", now, extended);
    if (!event) {
        db_end(1);
        return error ? error : "DATABASE_ERROR";
    }
    /* Phản hồi cho người đặt giống sự kiện, trừ trường "event". */
    *out = json_object_new_object();
    json_object_object_foreach(event, key, value) {
        if (strcmp(key, "event")) json_object_object_add(*out, key, json_object_get(value));
    }
    json_object_put(event);
    return NULL;
}

const char *bid(Session *s, json_object *in, json_object **out) {
    return order(s, in, out, 0);
}

const char *buy_now(Session *s, json_object *in, json_object **out) {
    return order(s, in, out, 1);
}
