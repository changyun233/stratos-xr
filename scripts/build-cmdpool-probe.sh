#!/usr/bin/env bash
# Cross-compile the headless synthetic D3D12 probe as an x86_64 Windows executable.
set -euo pipefail
cd "$(dirname "$0")/.."

output=${CMDPOOL_PROBE_OUT:-$PWD/build/cmdpool-probe}
toolchain=${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin
compiler=$toolchain/x86_64-w64-mingw32-clang
if [[ ! -x $compiler ]]; then
    echo 'LLVM-MinGW x86_64 compiler missing. Set LLVM_MINGW or prepare the existing FEX toolchain.' >&2
    exit 1
fi

mkdir -p "$output"
"$compiler" -std=c11 -O2 -Wall -Wextra -Werror -Wconversion -Wl,--no-insert-timestamp -s \
    tools/probes/cmdpool-probe.c -o "$output/cmdpool-probe.exe" -ld3d12 -ldxgi
"$toolchain/llvm-readobj" --file-headers --coff-imports "$output/cmdpool-probe.exe" > "$output/pe.txt"
sha256sum "$output/cmdpool-probe.exe"
