/* Lớp mỏng trên SQLite: chạy câu lệnh có tham số, trả kết quả dạng JSON. */
#include "server.h"
#include <locale.h>
#include <stdarg.h>
#include <stdio.h>
#include <wchar.h>
#include <wctype.h>

sqlite3 *db;

static sqlite3_stmt *prepare(const char *sql, const char *format, va_list args) {
    sqlite3_stmt *stmt = NULL;
    if (sqlite3_prepare_v2(db, sql, -1, &stmt, NULL) != SQLITE_OK) return NULL;
    for (int i = 0; format[i]; i++) {
        int rc = format[i] == 's'
            ? sqlite3_bind_text(stmt, i + 1, va_arg(args, const char *), -1, SQLITE_TRANSIENT)
            : sqlite3_bind_int64(stmt, i + 1, va_arg(args, long long));
        if (rc != SQLITE_OK) {
            sqlite3_finalize(stmt);
            return NULL;
        }
    }
    return stmt;
}

int db_run(const char *sql, const char *format, ...) {
    va_list args;
    va_start(args, format);
    sqlite3_stmt *stmt = prepare(sql, format, args);
    va_end(args);
    if (!stmt) return -1;
    int rc = sqlite3_step(stmt);
    sqlite3_finalize(stmt);
    return rc == SQLITE_DONE ? 0 : -1;
}

/* Một dòng thành một object, tên trường là tên cột. */
static json_object *row_json(sqlite3_stmt *stmt) {
    json_object *row = json_object_new_object();
    for (int i = 0; i < sqlite3_column_count(stmt); i++) {
        const char *name = sqlite3_column_name(stmt, i);
        if (sqlite3_column_type(stmt, i) == SQLITE_INTEGER) json_set_int(row, name, sqlite3_column_int64(stmt, i));
        else if (sqlite3_column_type(stmt, i) == SQLITE_NULL) json_object_object_add(row, name, NULL);
        else json_set_str(row, name, (const char *)sqlite3_column_text(stmt, i));
    }
    return row;
}

static json_object *collect(sqlite3_stmt *stmt) {
    if (!stmt) return NULL;
    json_object *rows = json_object_new_array();
    int rc;
    while ((rc = sqlite3_step(stmt)) == SQLITE_ROW) json_object_array_add(rows, row_json(stmt));
    sqlite3_finalize(stmt);
    if (rc == SQLITE_DONE) return rows;
    json_object_put(rows);
    return NULL;
}

json_object *db_rows(const char *sql, const char *format, ...) {
    va_list args;
    va_start(args, format);
    sqlite3_stmt *stmt = prepare(sql, format, args);
    va_end(args);
    return collect(stmt);
}

json_object *db_one(const char *sql, const char *format, ...) {
    va_list args;
    va_start(args, format);
    sqlite3_stmt *stmt = prepare(sql, format, args);
    va_end(args);
    json_object *rows = collect(stmt);
    json_object *row = rows ? json_object_get(json_object_array_get_idx(rows, 0)) : NULL;
    json_object_put(rows);
    return row;
}

int db_begin(void) {
    return db_run("BEGIN IMMEDIATE", "");
}

int db_end(int failed) {
    if (!failed && db_run("COMMIT", "") == 0) return 0;
    db_run("ROLLBACK", "");
    return -1;
}

/* contains_text(a, b): a có chứa b không, không phân biệt hoa thường (cả chữ có dấu).
 * lower() có sẵn của SQLite chỉ xử lý được ASCII. */
static void contains_text(sqlite3_context *ctx, int argc, sqlite3_value **argv) {
    (void)argc;
    wchar_t words[2][513];
    for (int i = 0; i < 2; i++) {
        const char *s = (const char *)sqlite3_value_text(argv[i]);
        size_t n = s ? mbstowcs(words[i], s, 513) : (size_t)-1;
        if (n > 512) {
            sqlite3_result_int(ctx, 0);
            return;
        }
        for (size_t j = 0; j < n; j++) words[i][j] = (wchar_t)towlower((wint_t)words[i][j]);
    }
    sqlite3_result_int(ctx, wcsstr(words[0], words[1]) != NULL);
}

static const char *SCHEMA =
    "CREATE TABLE IF NOT EXISTS server_starts ("
    "  id INTEGER PRIMARY KEY,"
    "  started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
    "CREATE TABLE IF NOT EXISTS users ("
    "  id INTEGER PRIMARY KEY,"
    "  username TEXT NOT NULL UNIQUE,"
    "  password_hash TEXT NOT NULL,"
    "  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
    "CREATE TABLE IF NOT EXISTS rooms ("
    "  id INTEGER PRIMARY KEY,"
    "  owner_user_id INTEGER NOT NULL REFERENCES users(id),"
    "  name TEXT NOT NULL,"
    "  description TEXT NOT NULL,"
    "  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK(status IN ('DRAFT','PUBLISHED','ACTIVE','FINISHED')),"
    "  version INTEGER NOT NULL DEFAULT 0,"
    "  published_at INTEGER,"
    "  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
    "CREATE TABLE IF NOT EXISTS items ("
    "  id INTEGER PRIMARY KEY,"
    "  room_id INTEGER NOT NULL REFERENCES rooms(id),"
    "  title TEXT NOT NULL,"
    "  description TEXT NOT NULL,"
    "  starting_price_vnd INTEGER NOT NULL CHECK(starting_price_vnd>=0),"
    "  buy_now_price_vnd INTEGER NOT NULL CHECK(buy_now_price_vnd>starting_price_vnd),"
    "  planned_start_at INTEGER NOT NULL CHECK(planned_start_at>0),"
    "  duration_sec INTEGER NOT NULL CHECK(duration_sec BETWEEN 30 AND 86400),"
    "  queue_position INTEGER NOT NULL,"
    "  status TEXT NOT NULL DEFAULT 'QUEUED');"
    "CREATE INDEX IF NOT EXISTS items_room_order ON items(room_id,queue_position);"
    "CREATE INDEX IF NOT EXISTS rooms_owner ON rooms(owner_user_id);";

/* Schema v3: thêm phần đấu giá. CSDL tạo từ bản cũ được nâng cấp, giữ nguyên dữ liệu. */
static const char *UPGRADE_V3 =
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
    "CREATE TABLE bids ("
    "  id INTEGER PRIMARY KEY,"
    "  item_id INTEGER NOT NULL REFERENCES items(id),"
    "  user_id INTEGER NOT NULL REFERENCES users(id),"
    "  amount_vnd INTEGER NOT NULL,"
    "  created_at_ms INTEGER NOT NULL);"
    "CREATE INDEX bids_by_item ON bids(item_id,id);"
    "CREATE TABLE participations ("
    "  item_id INTEGER NOT NULL REFERENCES items(id),"
    "  user_id INTEGER NOT NULL REFERENCES users(id),"
    "  PRIMARY KEY(item_id,user_id));"
    "PRAGMA user_version=3;";

static int execute_script(const char *sql) {
    return sqlite3_exec(db, sql, NULL, NULL, NULL) == SQLITE_OK ? 0 : -1;
}

long long db_open(const char *path) {
    if (sqlite3_open(path, &db) != SQLITE_OK) goto fail;
    sqlite3_busy_timeout(db, 250);
    if (!setlocale(LC_CTYPE, "C.UTF-8") ||
        sqlite3_create_function(db, "contains_text", 2, SQLITE_UTF8 | SQLITE_DETERMINISTIC,
                                NULL, contains_text, NULL, NULL) != SQLITE_OK ||
        execute_script("PRAGMA foreign_keys=ON")) goto fail;

    json_object *row = db_one("PRAGMA user_version", "");
    if (!row) goto fail;
    long long version = json_int(row, "user_version");
    json_object_put(row);
    if (version > 3) {
        fprintf(stderr, "storage: database schema is newer than server\n");
        goto close_db;
    }

    /* Tạo, nâng cấp và ghi lần khởi động trong cùng một transaction. */
    if (db_begin()) goto fail;
    int failed = execute_script(SCHEMA) || (version < 3 && execute_script(UPGRADE_V3)) ||
                 db_run("INSERT INTO server_starts DEFAULT VALUES", "");
    if (failed) fprintf(stderr, "storage: %s\n", sqlite3_errmsg(db));
    if (db_end(failed)) goto close_db;

    row = db_one("SELECT count(*) AS starts FROM server_starts", "");
    if (!row) goto fail;
    long long starts = json_int(row, "starts");
    json_object_put(row);
    return starts;
fail:
    fprintf(stderr, "storage: %s\n", sqlite3_errmsg(db));
close_db:
    sqlite3_close(db);
    db = NULL;
    return -1;
}
