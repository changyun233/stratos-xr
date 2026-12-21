#!/usr/bin/env bash
# Compile the standalone x86-64 Wine guest; no graphics stack or device is launched.
set -euo pipefail
cd "$(dirname "$0")/.."
toolchain=${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin
out=${WSI_PROBE_OUT:-$PWD/build/wsi-probe}
mkdir -p "$out"
"$toolchain/x86_64-w64-mingw32-clang" -std=c11 -O2 -Wall -Wextra -Werror \
    -Wl,--no-insert-timestamp tools/probes/wsi-present.c -o "$out/StratosWsiProbe.exe" \
    -ld3d12 -ldxgi -luser32
sha256sum "$out/StratosWsiProbe.exe"
