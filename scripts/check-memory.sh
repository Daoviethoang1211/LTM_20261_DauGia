#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
make clean
make CFLAGS='-O1 -g -std=c11 -Wall -Wextra -Wpedantic -Werror -MMD -MP -fsanitize=address,undefined -fno-omit-frame-pointer' test
# Python loads the ASan bridge only with the runtime preloaded. Python itself is not leak-clean, so leaks stay off here.
# Only the bridge tests run this way: PyQt5 wheels trip ASan inside Qt's own startup code, so the GUI tests run in plain `make test`.
(cd tests && LD_PRELOAD="$(cc -print-file-name=libasan.so)" ASAN_OPTIONS=detect_leaks=0 \
    python3 -m unittest -v test_bridge)
make clean
make
