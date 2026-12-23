#ifndef STORAGE_H
#define STORAGE_H
#include <sqlite3.h>
#include <json-c/json.h>
/* One format character per parameter: s = const char *, i = long long. */
sqlite3_stmt *db_prepare(sqlite3 *db, const char *sql, const char *format, ...);
int db_execute(sqlite3_stmt *stmt);
json_object *db_row(sqlite3_stmt *stmt);
int storage_open(sqlite3 **db, const char *path, long long *starts);
#endif
