#!/usr/bin/env bash
# Build one native reference and the two Windows geometry benchmark binaries.
set -euo pipefail
cd "$(dirname "$0")/.."

if (( $# > 1 )) || [[ ${1:-} != '' && $1 != --host-only ]]; then
    echo 'Usage: scripts/build-geometry-probe.sh [--host-only]' >&2
    exit 2
fi

output=${GEOMETRY_PROBE_OUT:-$PWD/build/geometry-probe}
toolchain=${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin
source=tools/probes/geometry-probe.c
flags=(-std=c11 -O2 -fno-lto -Wall -Wextra -Werror)
mkdir -p "$output"
"${GEOMETRY_HOST_CC:-cc}" "${flags[@]}" "$source" -o "$output/geometry-native"
if [[ ${1:-} == --host-only ]]; then
    exit 0
fi

for architecture in x86_64 arm64ec; do
    compiler=$toolchain/$architecture-w64-mingw32-clang
    if [[ ! -x $compiler ]]; then
        echo "LLVM-MinGW target compiler missing: $architecture. Set LLVM_MINGW or prepare the existing FEX toolchain." >&2
        exit 1
    fi
    "$compiler" "${flags[@]}" -Wl,--no-insert-timestamp "$source" -o "$output/geometry-$architecture.exe"
done
