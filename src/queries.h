#ifndef QUERIES_H
#define QUERIES_H
#include "storage.h"

int queries_init(sqlite3 *db);
json_object *search_items(sqlite3 *db, const char *query, long long from_at, long long to_at, long long offset);
json_object *user_history(sqlite3 *db, long long user, long long offset);
json_object *user_bids(sqlite3 *db, long long user, long long item, long long offset);

#endif
