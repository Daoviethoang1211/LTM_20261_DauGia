CC ?= cc
CPPFLAGS += -D_POSIX_C_SOURCE=200809L -Isrc $(shell pkg-config --cflags json-c sqlite3 libsodium)
CFLAGS ?= -O2 -g
CFLAGS += -std=c11 -Wall -Wextra -Wpedantic -Werror -MMD -MP
LDLIBS += $(shell pkg-config --libs json-c sqlite3 libsodium) -pthread
COMMON = build/frame.o build/protocol.o
# Client sources rebuilt as position-independent code for the PyQt5 ctypes bridge.
PIC = build/pic/client_bridge.o build/pic/client_net.o build/pic/frame.o build/pic/protocol.o
BIND ?= 127.0.0.1
HOST ?= 127.0.0.1
PORT ?= 5555
DB ?= var/auction.db
LOG ?= var/server.log

.PHONY: all test clean run demo client
all: build/server build/client build/libauction_client.a build/libauction_client.so
build/server: build/server.o build/storage.o build/app.o build/auction.o build/queries.o build/auth_worker.o $(COMMON)
	$(CC) $(CFLAGS) $^ $(LDLIBS) -o $@
build/libauction_client.a: build/client_net.o $(COMMON)
	$(AR) rcs $@ $^
build/libauction_client.so: $(PIC)
	$(CC) $(CFLAGS) -shared $^ $(shell pkg-config --libs json-c) -o $@
build/client: build/menu.o build/libauction_client.a
	$(CC) $(CFLAGS) $^ $(LDLIBS) -o $@
build/%.o: src/%.c
	@mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
build/pic/%.o: src/%.c
	@mkdir -p build/pic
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
	rm -f build/*.o build/*.d build/*.a build/*.so build/server build/client
	rm -rf build/pic
-include $(wildcard build/*.d build/pic/*.d)
