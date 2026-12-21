#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
toolchain=${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin
out=$PWD/build/idle-window
mkdir -p "$out"
"$toolchain/x86_64-w64-mingw32-clang" -std=c11 -O2 -Wall -Wextra -Werror -mwindows \
    -Wl,--no-insert-timestamp tools/probes/idle-window.c -o "$out/StratosIdleWindow.exe" -luser32 -lntdll
sha256sum "$out/StratosIdleWindow.exe"
