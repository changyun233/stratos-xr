#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
: "${LLVM_MINGW_ROOT:?Set LLVM_MINGW_ROOT to the local llvm-mingw toolchain}"
out=build/aot-pe
mkdir -p "$out"
mingw="$LLVM_MINGW_ROOT/bin"
x64_clang="$mingw/x86_64-w64-mingw32-clang"
"$x64_clang" -O2 -shared tools/aot/array_mix.S tools/aot/array_mix.def -o "$out/aot-leaf-x64.dll"
"$x64_clang" -std=gnu11 -O2 -Wall -Wextra -Werror tools/aot/bench_mixed.c -o "$out/bench-mixed-x64.exe"
"$mingw/llvm-readobj" --file-headers --coff-exports "$out/aot-leaf-x64.dll" > "$out/x64-dll.txt"
rg -q 'IMAGE_FILE_MACHINE_AMD64' "$out/x64-dll.txt"
rg -q 'Name: aot_leaf$' "$out/x64-dll.txt"
mkdir -p build/aot-sweep
for spec in array:112 byte:192; do
    "$x64_clang" -std=gnu11 -O2 -Wall -Wextra -Werror "-DTHRESHOLD=${spec#*:}" \
        tools/aot/bench_policy.c -o "build/aot-sweep/bench-policy-${spec%:*}.exe"
done
for control in FIXED_START NO_UPPERCASE; do
    "$x64_clang" -std=gnu11 -O2 -Wall -Wextra -Werror -DTHRESHOLD=192 "-D$control" \
        tools/aot/bench_policy.c -o "build/aot-sweep/bench-policy-$control.exe"
done
