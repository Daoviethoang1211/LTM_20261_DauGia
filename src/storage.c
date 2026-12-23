#include "storage.h"
#include <stdio.h>
#include <stdarg.h>

sqlite3_stmt *db_prepare(sqlite3 *db, const char *sql, const char *format, ...) {
    sqlite3_stmt *stmt = NULL;
    if (sqlite3_prepare_v2(db, sql, -1, &stmt, NULL) != SQLITE_OK) return NULL;
    va_list args;
    va_start(args, format);
    for (int i = 0; format[i]; i++) {
        int rc = format[i] == 's'
            ? sqlite3_bind_text(stmt, i + 1, va_arg(args, const char *), -1, SQLITE_TRANSIENT)
            : sqlite3_bind_int64(stmt, i + 1, va_arg(args, long long));
        if (rc != SQLITE_OK) { sqlite3_finalize(stmt); stmt = NULL; break; }
    }
    va_end(args);
    return stmt;
}
int db_execute(sqlite3_stmt *stmt) {
    if (!stmt) return -1;
    int rc = sqlite3_step(stmt);
    sqlite3_finalize(stmt);
    return rc == SQLITE_DONE ? 0 : -1;
}
json_object *db_row(sqlite3_stmt *stmt) {
    json_object *value = json_object_new_object();
    for (int i = 0; i < sqlite3_column_count(stmt); i++) {
        json_object *field = NULL;
        if (sqlite3_column_type(stmt, i) == SQLITE_INTEGER)
            field = json_object_new_int64(sqlite3_column_int64(stmt, i));
        else if (sqlite3_column_type(stmt, i) != SQLITE_NULL)
            field = json_object_new_string((const char *)sqlite3_column_text(stmt, i));
        json_object_object_add(value, sqlite3_column_name(stmt, i), field);
    }
    return value;
}

int storage_open(sqlite3 **db, const char *path, long long *starts) {
    sqlite3_stmt *stmt = NULL;
    if (sqlite3_open(path, db) != SQLITE_OK) goto fail;
    sqlite3_busy_timeout(*db, 250);
    if (sqlite3_exec(*db, "PRAGMA foreign_keys=ON;", NULL, NULL, NULL) != SQLITE_OK) goto fail;
    if (sqlite3_prepare_v2(*db, "PRAGMA user_version", -1, &stmt, NULL) != SQLITE_OK) goto fail;
    if (sqlite3_step(stmt) != SQLITE_ROW) goto fail;
    int version = sqlite3_column_int(stmt, 0);
    sqlite3_finalize(stmt); stmt = NULL;
    if (version > 3) { fprintf(stderr, "database schema is newer than server\n"); goto fail; }
    if (sqlite3_exec(*db,
        "BEGIN IMMEDIATE;"
        "CREATE TABLE IF NOT EXISTS server_starts ("
        "id INTEGER PRIMARY KEY, started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
        "CREATE TABLE IF NOT EXISTS users ("
        "id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,"
        "created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
        "CREATE TABLE IF NOT EXISTS rooms ("
        "id INTEGER PRIMARY KEY, owner_user_id INTEGER NOT NULL REFERENCES users(id),"
        "name TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'DRAFT' "
        "CHECK(status IN ('DRAFT','PUBLISHED','ACTIVE','FINISHED')),"
        "version INTEGER NOT NULL DEFAULT 0, published_at INTEGER,"
        "created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
        "CREATE TABLE IF NOT EXISTS items ("
        "id INTEGER PRIMARY KEY, room_id INTEGER NOT NULL REFERENCES rooms(id),"
        "title TEXT NOT NULL, description TEXT NOT NULL,"
        "starting_price_vnd INTEGER NOT NULL CHECK(starting_price_vnd>=0),"
        "buy_now_price_vnd INTEGER NOT NULL CHECK(buy_now_price_vnd>starting_price_vnd),"
        "planned_start_at INTEGER NOT NULL CHECK(planned_start_at>0),"
        "duration_sec INTEGER NOT NULL CHECK(duration_sec BETWEEN 30 AND 86400),"
        "queue_position INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'QUEUED');"
        "CREATE INDEX IF NOT EXISTS items_room_order ON items(room_id,queue_position);"
        "CREATE INDEX IF NOT EXISTS rooms_owner ON rooms(owner_user_id);", NULL, NULL, NULL) != SQLITE_OK) goto fail;
    if (version < 3 && sqlite3_exec(*db,
        "ALTER TABLE items ADD COLUMN started_at_ms INTEGER;"
        "ALTER TABLE items ADD COLUMN deadline_ms INTEGER;"
        "ALTER TABLE items ADD COLUMN warned INTEGER NOT NULL DEFAULT 0;"
        "ALTER TABLE items ADD COLUMN current_price_vnd INTEGER;"
        "ALTER TABLE items ADD COLUMN leader_user_id INTEGER REFERENCES users(id);"
        "ALTER TABLE items ADD COLUMN winner_user_id INTEGER REFERENCES users(id);"
        "ALTER TABLE items ADD COLUMN final_price_vnd INTEGER;"
        "ALTER TABLE items ADD COLUMN finish_method TEXT;"
        "ALTER TABLE items ADD COLUMN finished_at_ms INTEGER;"
        "CREATE UNIQUE INDEX one_live_item ON items(room_id) WHERE status='LIVE';"
        "CREATE TABLE bids (id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id),"
        "user_id INTEGER NOT NULL REFERENCES users(id), amount_vnd INTEGER NOT NULL, created_at_ms INTEGER NOT NULL);"
        "CREATE INDEX bids_by_item ON bids(item_id,id);"
        "CREATE TABLE participations (item_id INTEGER NOT NULL REFERENCES items(id),"
        "user_id INTEGER NOT NULL REFERENCES users(id), PRIMARY KEY(item_id,user_id));"
        "PRAGMA user_version=3;", NULL, NULL, NULL) != SQLITE_OK) goto fail;
    if (sqlite3_exec(*db,
        "INSERT INTO server_starts DEFAULT VALUES;"
        "COMMIT;", NULL, NULL, NULL) != SQLITE_OK) goto fail;
    if (sqlite3_prepare_v2(*db, "SELECT count(*) FROM server_starts", -1, &stmt, NULL) != SQLITE_OK) goto fail;
    if (sqlite3_step(stmt) != SQLITE_ROW) goto fail;
    *starts = sqlite3_column_int64(stmt, 0);
    sqlite3_finalize(stmt);
    return 0;
fail:
    fprintf(stderr, "storage: %s\n", *db ? sqlite3_errmsg(*db) : "open failed");
    sqlite3_finalize(stmt);
    if (*db) { sqlite3_exec(*db, "ROLLBACK", NULL, NULL, NULL); sqlite3_close(*db); *db = NULL; }
    return -1;
}
