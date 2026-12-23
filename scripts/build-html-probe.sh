#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/xr
"${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin/x86_64-w64-mingw32-clang++" \
    -std=c++17 -O2 -Wall -Wextra -Werror -static -s \
    -isystem external/Proton/lsteamclient/steamworks_sdk_162 \
    tools/xr/html-probe.cpp -lshell32 -o build/xr/HtmlProbe.exe
"${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin/x86_64-w64-mingw32-clang" \
    -std=c11 -O2 -Wall -Wextra -Werror -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    -DSTRATOS_NET_ONLY tools/auth-probe.c -o build/xr/NetProbe.exe -lwinhttp -luser32 -lkernel32
