#include "auction.h"
#include "protocol.h"
#include "storage.h"
#include <stdio.h>
#include <string.h>
#include <time.h>

#define WARNING_MS 30000LL

static long long clock_ms(clockid_t clock) {
    struct timespec ts;
    clock_gettime(clock, &ts);
    return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}
void auction_clock_init(App *app) {
    app->clock_offset_ms = clock_ms(CLOCK_REALTIME) - clock_ms(CLOCK_MONOTONIC);
}
long long auction_now(const App *app) {
    return app->clock_offset_ms + clock_ms(CLOCK_MONOTONIC);
}
int auction_timeout(const App *app) {
    long long delay = app->next_auction_ms - auction_now(app);
    return delay <= 0 ? 0 : delay < 250 ? (int)delay : 250;
}

/* Called inside the join or item-start transaction. A spectator counts once. */
int auction_join(App *app, long long room_id, long long user_id) {
    return db_execute(db_prepare(app->db,
        "INSERT OR IGNORE INTO participations(item_id,user_id) "
        "SELECT i.id,? FROM items i JOIN rooms r ON i.room_id=r.id "
        "WHERE i.room_id=? AND i.status='LIVE' AND r.owner_user_id<>?",
        "iii", user_id, room_id, user_id));
}

/* Build the event from the exact row being committed. No socket output on rollback. */
static json_object *commit_event(App *app, long long room, long long item,
                                 const char *name, long long now, int extended) {
    sqlite3 *db = app->db;
    if (db_execute(db_prepare(db,
        "UPDATE rooms SET version=version+1, status=CASE "
        "WHEN NOT EXISTS(SELECT 1 FROM items WHERE room_id=rooms.id AND status IN ('LIVE','QUEUED')) "
        "THEN 'FINISHED' WHEN EXISTS(SELECT 1 FROM items WHERE room_id=rooms.id AND status='LIVE') "
        "THEN 'ACTIVE' ELSE status END WHERE id=?", "i", room)) < 0) return NULL;
    sqlite3_stmt *stmt = db_prepare(db,
        "SELECT i.room_id,i.id AS item_id,i.title,i.status,i.started_at_ms,i.deadline_ms,"
        "i.current_price_vnd,i.leader_user_id,i.winner_user_id,i.final_price_vnd,i.finish_method,"
        "i.finished_at_ms,r.version,r.status AS room_status FROM items i JOIN rooms r ON i.room_id=r.id "
        "WHERE i.id=?", "i", item);
    json_object *msg = stmt && sqlite3_step(stmt) == SQLITE_ROW ? db_row(stmt) : NULL;
    sqlite3_finalize(stmt);
    if (!msg || sqlite3_exec(db, "COMMIT", NULL, NULL, NULL) != SQLITE_OK) {
        json_object_put(msg);
        return NULL;
    }
    app->next_auction_ms = 0;
    json_object_object_add(msg, "event", json_object_new_string(name));
    json_object_object_add(msg, "server_time_ms", json_object_new_int64(now));
    json_object_object_add(msg, "extended", json_object_new_boolean(extended));
    for (int i = 0; i < APP_CLIENT_MAX; i++) {
        const Session *s = &app->sessions[i];
        if (s->connected && s->room_id == room) app->emit(app->context, i, json_object_get(msg));
    }
    json_object *winner = NULL, *final_price = NULL;
    json_object_object_get_ex(msg, "winner_user_id", &winner);
    json_object_object_get_ex(msg, "final_price_vnd", &final_price);
    fprintf(stderr, "time_ms=%lld event=%s room_id=%lld item_id=%lld extended=%d "
            "winner_user_id=%lld final_price_vnd=%lld\n", now, name, room, item, extended,
            (long long)json_object_get_int64(winner), (long long)json_object_get_int64(final_price));
    return msg;
}

static int finish(sqlite3 *db, long long item, long long now, long long buyer) {
    sqlite3_stmt *stmt;
    if (buyer) {
        stmt = db_prepare(db,
            "UPDATE items SET status='SOLD',winner_user_id=?,final_price_vnd=buy_now_price_vnd,"
            "finish_method='BUY_NOW',finished_at_ms=? WHERE id=? AND status IN ('LIVE','QUEUED')",
            "iii", buyer, now, item);
    } else {
        stmt = db_prepare(db,
            "UPDATE items SET status=CASE WHEN leader_user_id IS NULL THEN 'UNSOLD' ELSE 'SOLD' END,"
            "winner_user_id=leader_user_id,final_price_vnd=CASE WHEN leader_user_id IS NOT NULL "
            "THEN current_price_vnd END,finish_method='TIMEOUT',finished_at_ms=? "
            "WHERE id=? AND status='LIVE' AND deadline_ms<=?", "iii", now, item, now);
    }
    return db_execute(stmt) == 0 && sqlite3_changes(db) == 1 ? 0 : -1;
}

static int timer_event(App *app, long long room, long long item, long long now,
                       int queued, long long deadline) {
    sqlite3 *db = app->db;
    const char *name;
    if (sqlite3_exec(db, "BEGIN IMMEDIATE", NULL, NULL, NULL) != SQLITE_OK) return -1;
    if (queued) {
        name = "ITEM_STARTED";
        if (db_execute(db_prepare(db,
            "UPDATE items SET status='LIVE',current_price_vnd=starting_price_vnd,"
            "started_at_ms=?,deadline_ms=?+duration_sec*1000 WHERE id=? AND status='QUEUED'",
            "iii", now, now, item)) < 0 || sqlite3_changes(db) != 1) goto fail;
        for (int i = 0; i < APP_CLIENT_MAX; i++) {
            const Session *s = &app->sessions[i];
            if (s->connected && s->room_id == room && auction_join(app, room, s->user_id) < 0) goto fail;
        }
    } else if (now >= deadline) {
        name = "ITEM_FINISHED";
        if (finish(db, item, now, 0) < 0) goto fail;
    } else {
        name = "TIME_WARNING";
        if (db_execute(db_prepare(db, "UPDATE items SET warned=1 WHERE id=? AND status='LIVE' AND warned=0",
                                  "i", item)) < 0 || sqlite3_changes(db) != 1) goto fail;
    }
    json_object *event = commit_event(app, room, item, name, now, 0);
    if (!event) goto fail;
    json_object_put(event);
    return 0;
fail:
    sqlite3_exec(db, "ROLLBACK", NULL, NULL, NULL);
    return -1;
}

/* Only the live item or the head of each idle room is eligible. Cache the
 * next wakeup until publication, a bid, a sale or a timer changes the schedule. */
int auction_tick(App *app, long long now) {
    while (now >= app->next_auction_ms) {
        sqlite3_stmt *stmt = db_prepare(app->db,
            "SELECT i.room_id,i.id,i.status='QUEUED',i.deadline_ms,"
            "CASE WHEN i.status='QUEUED' THEN i.planned_start_at*1000 "
            "WHEN i.warned THEN i.deadline_ms ELSE i.deadline_ms-? END AS due "
            "FROM rooms r JOIN items i ON i.id=("
            "SELECT id FROM items WHERE room_id=r.id AND status IN ('LIVE','QUEUED') "
            "ORDER BY queue_position,id LIMIT 1) "
            "WHERE r.status IN ('PUBLISHED','ACTIVE') ORDER BY due,i.id LIMIT 1", "i", WARNING_MS);
        if (!stmt) return -1;
        int rc = sqlite3_step(stmt);
        if (rc != SQLITE_ROW) {
            sqlite3_finalize(stmt);
            if (rc != SQLITE_DONE) return -1;
            app->next_auction_ms = INT64_MAX;
            break;
        }
        long long room = sqlite3_column_int64(stmt, 0), item = sqlite3_column_int64(stmt, 1);
        int queued = sqlite3_column_int(stmt, 2);
        long long deadline = sqlite3_column_int64(stmt, 3);
        long long due = sqlite3_column_int64(stmt, 4);
        sqlite3_finalize(stmt);
        if (due > now) { app->next_auction_ms = due; break; }
        if (timer_event(app, room, item, now, queued, deadline) < 0) return -1;
    }
    return 0;
}

json_object *auction_order(App *app, const Session *session, json_object *id,
                           long long item, long long amount, int buy) {
    sqlite3 *db = app->db;
    long long room = session->room_id, user = session->user_id;
    if (!room) return protocol_error(id, "NOT_IN_ROOM");
    if (item <= 0 || (!buy && amount < 0)) return protocol_error(id, "INVALID_REQUEST");
    if (sqlite3_exec(db, "BEGIN IMMEDIATE", NULL, NULL, NULL) != SQLITE_OK)
        return protocol_error(id, "DATABASE_ERROR");
    const char *error = "DATABASE_ERROR";
    sqlite3_stmt *stmt = db_prepare(db,
        "SELECT r.owner_user_id,i.status='LIVE',i.status='QUEUED',i.deadline_ms,"
        "coalesce(i.current_price_vnd,i.starting_price_vnd),i.buy_now_price_vnd "
        "FROM items i JOIN rooms r ON r.id=i.room_id WHERE i.id=? AND r.id=? AND r.status<>'DRAFT'",
        "ii", item, room);
    if (!stmt) goto fail;
    int rc = sqlite3_step(stmt);
    if (rc != SQLITE_ROW) {
        sqlite3_finalize(stmt);
        if (rc == SQLITE_DONE) error = "NOT_FOUND";
        goto fail;
    }
    long long owner = sqlite3_column_int64(stmt, 0);
    int live = sqlite3_column_int(stmt, 1), queued = sqlite3_column_int(stmt, 2);
    long long deadline = sqlite3_column_int64(stmt, 3), price = sqlite3_column_int64(stmt, 4);
    long long buy_price = sqlite3_column_int64(stmt, 5);
    sqlite3_finalize(stmt);
    long long now = auction_now(app);
    if (owner == user) { error = "FORBIDDEN"; goto fail; }
    if ((!live && !queued) || (live && now >= deadline)) { error = "ITEM_FINISHED"; goto fail; }
    int extended = 0;
    if (buy) {
        if (buy_price <= price) { error = "BUY_NOW_UNAVAILABLE"; goto fail; }
        if (finish(db, item, now, user) < 0 ||
            db_execute(db_prepare(db, "INSERT OR IGNORE INTO participations(item_id,user_id) VALUES(?,?)",
                                  "ii", item, user)) < 0) goto fail;
    } else {
        if (!live) { error = "ITEM_NOT_LIVE"; goto fail; }
        if (amount < price + 10000) { error = "BID_TOO_LOW"; goto fail; }
        extended = deadline - now <= WARNING_MS;
        if (extended) deadline = now + WARNING_MS;
        if (db_execute(db_prepare(db, "INSERT INTO bids(item_id,user_id,amount_vnd,created_at_ms) VALUES(?,?,?,?)",
                                  "iiii", item, user, amount, now)) < 0 ||
            db_execute(db_prepare(db, "UPDATE items SET current_price_vnd=?,leader_user_id=?,deadline_ms=? "
                                  "WHERE id=? AND status='LIVE'", "iiii", amount, user, deadline, item)) < 0 ||
            sqlite3_changes(db) != 1) goto fail;
    }
    json_object *event = commit_event(app, room, item, buy ? "ITEM_FINISHED" : "BID_ACCEPTED", now, extended);
    if (!event) goto fail;
    /* A response is distinct from the unsolicited room event. */
    json_object *data = json_object_new_object();
    json_object_object_foreach(event, key, value) {
        if (strcmp(key, "event")) json_object_object_add(data, key, json_object_get(value));
    }
    json_object_put(event);
    return protocol_success(id, data);
fail:
    sqlite3_exec(db, "ROLLBACK", NULL, NULL, NULL);
    return protocol_error(id, error);
}
