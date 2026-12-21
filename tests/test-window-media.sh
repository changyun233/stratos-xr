#!/usr/bin/env bash
# Linux host test. First run scripts/build-window-media.sh to prepare the
# patched Wine tree and generated headers. No device, game or prefix is needed.
# The timeout catches the original synchronous wait under simulated contention.
set -euo pipefail
cd "$(dirname "$0")/.."
base=build/mf/window-current
if [[ ! -f "$base/wine-build/include/mfmediaengine.h" ]]; then
    echo 'Run scripts/build-window-media.sh first.' >&2
    exit 1
fi
out=$(mktemp -d "$PWD/build/mf/test-XXXXXXXX")
trap 'rm -f "$out/window-media"; rmdir "$out"' EXIT
# Drop the unrelated Wine entry points and their external DLL dependencies.
gcc -O2 -std=gnu11 -pthread -fshort-wchar -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -D_WIN64 -D_WIN32 -D__WINESRC__ -DWINE_NO_DEBUG_MSGS -DWINE_NO_TRACE_MSGS \
    -I"$base/wine-build/include" -I"$base/wine-src/include" -I"$base/wine-src" \
    tests/window-media.c -o "$out/window-media"
timeout 15 "$out/window-media"
