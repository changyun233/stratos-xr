#!/usr/bin/env bash
# Use the production pool header from either a source tree or the patch.
set -euo pipefail
lab=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$lab/../.." && pwd)
production=${1:-"$root/patches/wine/window-mf-pool.patch"}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
if [[ $production == *.patch ]]; then
    unit=dlls/winegstreamer/mf_pool.h
    mkdir -p "$work/$(dirname "$unit")"
    awk '$1=="diff" && $2=="--git" { section=($4=="b/dlls/winegstreamer/mf_pool.h") }
         section { print; found=1 } END { if (!found) exit 1 }' "$production" |
        patch --batch --forward --fuzz=0 -p1 -d "$work"
    production="$work/$unit"
fi
[[ $(basename "$production") == mf_pool.h && -f $production ]]
"${CC:-clang}" -std=c11 -D_POSIX_C_SOURCE=200809L -Wall -Wextra -Werror -O1 -g -pthread \
    -fsanitize=address,undefined -fno-sanitize-recover=all \
    -I"$(dirname "$production")" "$lab/test-pool.c" -o "$work/test-pool"
# The fixture verifies both backing and proxy/pool allocation balances.
# Callers outside a ptrace-restricted sandbox may also enable LeakSanitizer.
ASAN_OPTIONS="${ASAN_OPTIONS:-detect_leaks=0}" timeout 30s "$work/test-pool"
