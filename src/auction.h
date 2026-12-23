#ifndef AUCTION_H
#define AUCTION_H
#include "app.h"

void auction_clock_init(App *app);
long long auction_now(const App *app);
int auction_tick(App *app, long long now);
int auction_timeout(const App *app);
int auction_join(App *app, long long room_id, long long user_id);
json_object *auction_order(App *app, const Session *session, json_object *id,
                           long long item_id, long long amount, int buy);

#endif
