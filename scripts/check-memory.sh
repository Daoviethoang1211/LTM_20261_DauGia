#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
make clean
make CFLAGS='-O1 -g -std=c11 -Wall -Wextra -Wpedantic -Werror -MMD -MP -fsanitize=address,undefined -fno-omit-frame-pointer' test
# Python loads the ASan bridge only with the runtime preloaded. Python itself is not leak-clean, so leaks stay off here.
(cd tests && LD_PRELOAD="$(cc -print-file-name=libasan.so)" ASAN_OPTIONS=detect_leaks=0 \
    python3 -m unittest -v test_bridge test_gui_network)
make clean
make
