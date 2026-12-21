#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
out=build/window-tray/StratosTray.exe
mkdir -p build/window-tray
clang --target=x86_64-w64-mingw32 --sysroot="$PWD/build/mingw/usr/x86_64-w64-mingw32" \
    -fuse-ld=lld -O2 -nostdlib -mwindows -Wl,-e,mainCRTStartup,--no-insert-timestamp \
    tools/probes/window-tray.c -o "$out" -lkernel32
sha256sum "$out"
