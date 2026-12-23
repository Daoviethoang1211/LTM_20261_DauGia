#ifndef CLIENT_BRIDGE_H
#define CLIENT_BRIDGE_H
#ifdef __cplusplus
extern "C" {
#endif
/* Flat API over client_net for ctypes. JSON crosses the boundary as UTF-8 text. */
typedef struct BridgeClient BridgeClient;
/* json is borrowed for the duration of the call only. */
typedef void (*BridgeEvent)(const char *json, void *context);
BridgeClient *bridge_open(const char *host, int port);           /* NULL on failure */
void bridge_close(BridgeClient *client);                         /* closes socket and frees handle */
/* Wakes a blocked request/receive on the owning thread; the only call safe from another thread. */
void bridge_interrupt(BridgeClient *client);
/* Response JSON to free with bridge_free, or NULL: disconnected, timed out or invalid payload.
   Events that arrive before the response are passed to callback, which may be NULL. */
char *bridge_request(BridgeClient *client, const char *command, const char *payload_json,
                     BridgeEvent callback, void *context);
/* 1: *json is a message to free with bridge_free, 0: timeout, -1: disconnected/error. */
int bridge_receive(BridgeClient *client, int timeout_ms, char **json);
void bridge_free(char *json);
#ifdef __cplusplus
}
#endif
#endif
