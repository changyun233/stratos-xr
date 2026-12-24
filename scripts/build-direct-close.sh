#!/usr/bin/env bash
# Build the opt-in, same-PID Windows normal-close verification helper.
set -euo pipefail
cd "$(dirname "$0")/.."
cc="${LLVM_MINGW_ROOT:?Set LLVM_MINGW_ROOT}/bin/x86_64-w64-mingw32-clang"
mkdir -p build
"$cc" -O2 -Wall -Wextra -Werror -municode tools/probes/normal_close.c -o build/StratosCloseProof.exe
