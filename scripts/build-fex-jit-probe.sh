#!/usr/bin/env bash
# Build an x86_64 Windows probe and its Linux reference executable.
set -euo pipefail
cd "$(dirname "$0")/.."

if (( $# > 1 )) || [[ ${1:-} != '' && $1 != --host-only ]]; then
    echo 'Usage: scripts/build-fex-jit-probe.sh [--host-only]' >&2
    exit 2
fi

output=${FEX_JIT_PROBE_OUT:-$PWD/build/fex-jit}
mingw=${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin
compiler=$mingw/x86_64-w64-mingw32-clang
source=tools/probes/fex-jit
if [[ ${1:-} != --host-only && ! -x $compiler ]]; then
    echo 'LLVM-MinGW x86_64 compiler missing. Set LLVM_MINGW or prepare the existing FEX toolchain.' >&2
    exit 1
fi

mkdir -p "$output"
python3 -B "$source/generate.py" "$output/generated"
flags=(-std=c11 -O2 -fno-lto -Wall -Wextra -Wconversion -Werror "-I$output/generated")
sources=("$source/probe.c" "$output"/generated/bank-{0,1,2,3}.c)
"${FEX_PROBE_HOST_CC:-cc}" "${flags[@]}" "${sources[@]}" -o "$output/fex-jit-native"
if [[ ${1:-} == --host-only ]]; then
    exit 0
fi
"$compiler" "${flags[@]}" -ffreestanding -fno-stack-protector -fno-unwind-tables -fno-asynchronous-unwind-tables \
    -nostdlib -Wl,--entry,mainCRTStartup -Wl,--subsystem,console -Wl,--no-insert-timestamp -s \
    "${sources[@]}" -o "$output/fex-jit-x86_64.exe" -lkernel32
"$mingw/llvm-readobj" --file-headers --sections --coff-imports "$output/fex-jit-x86_64.exe" > "$output/pe.txt"
sha256sum "$output/fex-jit-x86_64.exe"
