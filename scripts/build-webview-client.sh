#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/xr/webview
out=build/xr/webview/steamclient64.dll
compiler="${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin/x86_64-w64-mingw32-clang"
"${compiler}++" -std=c++17 -O2 -Wall -Wextra -Werror -static -s -shared \
  -isystem external/Proton/lsteamclient/steamworks_sdk_156 \
  tools/xr/html-client.cpp tools/xr/html-client020.cpp tools/xr/html-surface.cpp -o "$out"
printf 'Wine builtin DLL\000' | dd of="$out" bs=1 seek=64 conv=notrunc status=none
