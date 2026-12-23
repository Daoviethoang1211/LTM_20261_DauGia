CC ?= cc
CPPFLAGS += -D_POSIX_C_SOURCE=200809L -Isrc $(shell pkg-config --cflags json-c sqlite3 libsodium)
CFLAGS ?= -O2 -g
CFLAGS += -std=c11 -Wall -Wextra -Wpedantic -Werror -MMD -MP
JSON_LIBS = $(shell pkg-config --libs json-c)
SERVER = $(addprefix build/,server.o app.o room.o auction.o db.o protocol.o)
CLIENT = build/client.o build/protocol.o
BIND ?= 127.0.0.1
HOST ?= 127.0.0.1
PORT ?= 5555
DB ?= var/auction.db
LOG ?= var/server.log

.PHONY: all test clean run demo client
all: build/server build/client build/libauction_client.so
build/server: $(SERVER)
	$(CC) $(CFLAGS) $^ $(shell pkg-config --libs json-c sqlite3 libsodium) -o $@
build/client: build/menu.o $(CLIENT)
	$(CC) $(CFLAGS) $^ $(JSON_LIBS) -o $@
# GUI PyQt5 nạp thư viện này qua ctypes (gui/bridge.py).
build/libauction_client.so: $(CLIENT)
	$(CC) $(CFLAGS) -shared $^ $(JSON_LIBS) -o $@
build/%.o: src/%.c
	@mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -fPIC -c $< -o $@
test: all
	python3 -m unittest discover -s tests -p '*.py' -v
run: all
	@mkdir -p "$(dir $(DB))" "$(dir $(LOG))"
	./build/server "$(BIND)" "$(PORT)" "$(DB)" $(if $(LOG),"$(LOG)")
demo: all
	bash scripts/demo-clients.sh "$(HOST)" "$(PORT)"
client: all
	./build/client "$(HOST)" "$(PORT)"
clean:
	rm -rf build
-include $(wildcard build/*.d)
