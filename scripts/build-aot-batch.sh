#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bin="${LLVM_MINGW_ROOT:?Set LLVM_MINGW_ROOT}/bin"
flags=(-std=gnu11 -O2 -Wall -Wextra -Werror)
bench_flags=()
output=build/aot-batch
case "${1:-}" in
    "") ;;
    --pack-inputs)
        output=build/aot-batch-packed
        bench_flags=(-DPACK_BATCH_INPUTS)
        ;;
    *) echo "Usage: $0 [--pack-inputs]" >&2; exit 2 ;;
esac
if (( $# > 1 )); then echo "Usage: $0 [--pack-inputs]" >&2; exit 2; fi
for type in array byte; do
    src=build/aot-pe
    entry=array_mix
    if [[ $type == byte ]]; then src=build/aot-byte; entry=ascii_fold_sum; fi
    bash scripts/build-aot-pe-leaf.sh "$type"
    out=$output/$type
    mkdir -p "$out"
    cp "$src/check-mixed-x64.exe" "$out/"
    printf 'EXPORTS\n    aot_leaf=%s\n' "$entry" > "$out/leaf.def"
    "$bin/x86_64-w64-mingw32-clang" -shared "tools/aot/$entry.S" "$out/leaf.def" -o "$out/aot-leaf-x64.dll"
    "$bin/arm64ec-w64-mingw32-clang" "${flags[@]}" -shared -DBUILD_BATCH_DLL tools/aot/{export_leaf,batch}.c \
        "$src/lifted.c" -o "$out/aot-leaf-arm64ec.dll"
    "$bin/llvm-readobj" --coff-exports --coff-load-config "$out/aot-leaf-arm64ec.dll" > "$out/exports.txt"
    for name in aot_batch aot_leaf; do grep -q "Name: $name$" "$out/exports.txt"; done
    grep -q 'CHPEMetadata' "$out/exports.txt"
    "$bin/x86_64-w64-mingw32-clang" "${flags[@]}" "${bench_flags[@]}" tools/aot/bench_batch.c -o "$out/bench-mixed-x64.exe"
    common=(tools/aot/{bench_batch,batch}.c "$src/lifted.c")
    clang "${flags[@]}" "${bench_flags[@]}" "-DORIGINAL_ENTRY=$entry" "tools/aot/$entry.S" -Wl,-z,noexecstack -fsanitize=address,undefined -fno-sanitize-recover=all "${common[@]}" -o "$out/check-host"
    aarch64-linux-gnu-gcc "${flags[@]}" "${bench_flags[@]}" -static "${common[@]}" -o "$out/check-arm"
    "$out/check-host" > "$out/host.bin"
    qemu-aarch64 "$out/check-arm" > "$out/arm.bin"
    cmp "$out/host.bin" "$out/arm.bin"
    echo "$type batch checks passed"
done
