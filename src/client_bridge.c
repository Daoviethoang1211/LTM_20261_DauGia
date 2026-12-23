#include "client_bridge.h"
#include "client_net.h"
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>

struct BridgeClient { ClientConnection net; };
typedef struct { BridgeEvent callback; void *context; } Forward;

static char *text(json_object *value) {
    const char *s = json_object_to_json_string_ext(value, JSON_C_TO_STRING_PLAIN);
    return s ? strdup(s) : NULL;
}
/* client_request lends the event only during this call, so copy it before handing it on. */
static void forward(json_object *event, void *context) {
    Forward *f = context;
    char *s = text(event);
    if (s) f->callback(s, f->context);
    free(s);
}
BridgeClient *bridge_open(const char *host, int port) {
    BridgeClient *client = malloc(sizeof *client);
    if (!client || client_connect(&client->net, host, port) < 0) { free(client); return NULL; }
    return client;
}
void bridge_close(BridgeClient *client) {
    if (!client) return;
    client_close(&client->net); free(client);
}
void bridge_interrupt(BridgeClient *client) {
    /* shutdown keeps the fd valid but makes poll/recv on the owning thread return at once. */
    if (client && client->net.fd >= 0) shutdown(client->net.fd, SHUT_RDWR);
}
char *bridge_request(BridgeClient *client, const char *command, const char *payload_json,
                     BridgeEvent callback, void *context) {
    json_object *payload = json_tokener_parse(payload_json);
    if (!json_object_is_type(payload, json_type_object)) { json_object_put(payload); return NULL; }
    Forward f = {callback, context};
    json_object *reply = client_request(&client->net, command, payload, callback ? forward : NULL, &f);
    json_object_put(payload);
    char *result = reply ? text(reply) : NULL;
    json_object_put(reply);
    return result;
}
int bridge_receive(BridgeClient *client, int timeout_ms, char **json) {
    json_object *message = NULL;
    *json = NULL;
    int rc = client_receive(&client->net, timeout_ms, &message);
    if (rc == 1) {
        *json = text(message); json_object_put(message);
        if (!*json) rc = -1;
    }
    return rc;
}
void bridge_free(char *json) { free(json); }
