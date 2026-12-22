#!/usr/bin/env bash
# Isolated x86-64 Wine guest. The two DXBC arrays are public vkd3d-proton test inputs.
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
compiler=${LLVM_MINGW:-$repo/build/fibers/toolchain}/bin/x86_64-w64-mingw32-clang
source_tree=${VKD3D_SOURCE:-$repo/external/Proton/vkd3d-proton}
out=${TURNIP_DRAW_OUT:-$repo/build/turnip-draw}
mkdir -p "$out"
"$compiler" -std=c11 -O2 -Wall -Wextra -Werror -Wl,--no-insert-timestamp \
    -I"$source_tree/tests/shaders/render_target/headers" "$repo/tools/probes/turnip-draw/draw.c" \
    -o "$out/StratosDraw.exe" -ld3d12 -ldxgi
sha256sum "$out/StratosDraw.exe"
