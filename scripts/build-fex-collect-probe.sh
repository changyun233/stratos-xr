#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/fex-collect-probe
out=build/fex-collect-probe/StratosFexCollectProbe.exe
clang --target=x86_64-w64-mingw32 --sysroot="$PWD/build/mingw/usr/x86_64-w64-mingw32" \
    -Wall -Wextra -Werror -std=c11 -fuse-ld=lld -O2 -nostdlib -mwindows \
    -Wl,-e,mainCRTStartup,--no-insert-timestamp tools/probes/fex-collect.c -o "$out" -lkernel32
sha256sum "$out"
