#include "queries.h"
#include <locale.h>
#include <stdlib.h>
#include <wchar.h>
#include <wctype.h>

#define PAGE_SIZE 10

/* SQLite's built-in lower() only folds ASCII. Our searchable fields are
 * validated UTF-8 with a maximum of 512 bytes. Keep accents significant. */
static void contains_text(sqlite3_context *ctx, int argc, sqlite3_value **argv) {
    (void)argc;
    wchar_t words[2][513];
    for (int i = 0; i < 2; i++) {
        const char *s = (const char *)sqlite3_value_text(argv[i]);
        size_t n = s ? mbstowcs(words[i], s, 513) : (size_t)-1;
        if (n > 512) { sqlite3_result_int(ctx, 0); return; }
        for (size_t j = 0; j < n; j++) words[i][j] = towlower(words[i][j]);
    }
    sqlite3_result_int(ctx, wcsstr(words[0], words[1]) != NULL);
}
int queries_init(sqlite3 *db) {
    if (!setlocale(LC_CTYPE, "C.UTF-8")) return -1;
    return sqlite3_create_function(db, "contains_text", 2, SQLITE_UTF8 | SQLITE_DETERMINISTIC,
                                   NULL, contains_text, NULL, NULL) == SQLITE_OK ? 0 : -1;
}

/* Read one extra row to avoid offering a nonexistent page. */
static json_object *page(sqlite3_stmt *stmt, const char *key, long long offset) {
    if (!stmt) return NULL;
    json_object *rows = json_object_new_array();
    int rc;
    while ((rc = sqlite3_step(stmt)) == SQLITE_ROW && json_object_array_length(rows) < PAGE_SIZE)
        json_object_array_add(rows, db_row(stmt));
    sqlite3_finalize(stmt);
    if (rc != SQLITE_ROW && rc != SQLITE_DONE) { json_object_put(rows); return NULL; }
    json_object *data = json_object_new_object();
    json_object_object_add(data, key, rows);
    json_object_object_add(data, "next_offset", rc == SQLITE_ROW ? json_object_new_int64(offset + PAGE_SIZE) : NULL);
    return data;
}

json_object *search_items(sqlite3 *db, const char *query, long long from_at, long long to_at, long long offset) {
    return page(db_prepare(db,
        "SELECT i.id,i.room_id,r.name AS room_name,i.title,i.description,i.status,i.queue_position,"
        "i.planned_start_at,i.duration_sec,i.starting_price_vnd,i.buy_now_price_vnd,i.started_at_ms,"
        "i.deadline_ms,i.current_price_vnd,i.leader_user_id,i.winner_user_id,i.final_price_vnd,"
        "i.finish_method,i.finished_at_ms FROM items i JOIN rooms r ON r.id=i.room_id "
        "WHERE r.status<>'DRAFT' AND i.planned_start_at>=?1 AND i.planned_start_at<?2 "
        "AND (?3='' OR contains_text(i.title,?3) OR contains_text(i.description,?3)) "
        "ORDER BY CASE i.status WHEN 'LIVE' THEN 0 WHEN 'QUEUED' THEN 1 ELSE 2 END,"
        "i.planned_start_at,i.room_id,i.queue_position,i.id LIMIT ?4 OFFSET ?5",
        "iisii", from_at, to_at, query, PAGE_SIZE + 1LL, offset), "items", offset);
}

/* One participation per item. Count bids before classifying the outcome,
 * so multiple bids never inflate totals and spectators never count as losses. */
#define HISTORY_CTE \
    "WITH mine AS (SELECT item_id,count(*) AS bid_count,max(amount_vnd) AS my_highest_vnd " \
    "FROM bids WHERE user_id=?1 GROUP BY item_id), " \
    "results AS (SELECT p.item_id,coalesce(m.bid_count,0) AS bid_count,m.my_highest_vnd," \
    "CASE WHEN i.status='LIVE' THEN 'LIVE' " \
    "WHEN i.winner_user_id=?1 AND i.finish_method='BUY_NOW' THEN 'BOUGHT' " \
    "WHEN i.winner_user_id=?1 THEN 'WON' WHEN m.bid_count>0 THEN 'LOST' ELSE 'VIEWED' END AS outcome " \
    "FROM participations p JOIN items i ON i.id=p.item_id LEFT JOIN mine m ON m.item_id=i.id " \
    "WHERE p.user_id=?1) "

json_object *user_history(sqlite3 *db, long long user, long long offset) {
    sqlite3_stmt *stmt = db_prepare(db, HISTORY_CTE
        "SELECT count(*) AS total,count(CASE WHEN outcome='LIVE' THEN 1 END) AS live,"
        "count(CASE WHEN outcome='WON' THEN 1 END) AS won,count(CASE WHEN outcome='LOST' THEN 1 END) AS lost,"
        "count(CASE WHEN outcome='BOUGHT' THEN 1 END) AS bought,count(CASE WHEN outcome='VIEWED' THEN 1 END) AS viewed,"
        "coalesce(sum(bid_count),0) AS bids FROM results", "i", user);
    json_object *summary = stmt && sqlite3_step(stmt) == SQLITE_ROW ? db_row(stmt) : NULL;
    sqlite3_finalize(stmt);
    if (!summary) return NULL;
    json_object *data = page(db_prepare(db, HISTORY_CTE
        "SELECT x.*,i.room_id,r.name AS room_name,i.title,i.status,i.started_at_ms,i.finished_at_ms,"
        "i.current_price_vnd,i.deadline_ms,i.leader_user_id,i.final_price_vnd,i.winner_user_id,i.finish_method "
        "FROM results x JOIN items i ON i.id=x.item_id JOIN rooms r ON r.id=i.room_id "
        "ORDER BY coalesce(i.finished_at_ms,i.started_at_ms) DESC,i.id DESC LIMIT ?2 OFFSET ?3",
        "iii", user, PAGE_SIZE + 1LL, offset), "history", offset);
    if (!data) { json_object_put(summary); return NULL; }
    json_object_object_add(data, "summary", summary);
    return data;
}

json_object *user_bids(sqlite3 *db, long long user, long long item, long long offset) {
    return page(db_prepare(db,
        "SELECT item_id,amount_vnd,created_at_ms FROM bids WHERE user_id=? AND item_id=? "
        "ORDER BY id DESC LIMIT ? OFFSET ?", "iiii", user, item, PAGE_SIZE + 1LL, offset), "bids", offset);
}
