#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
common=(-std=gnu11 -O2 -Wall -Wextra -Werror tools/aot/check_leaf.c)
case "${1:-array}" in
    array) out=build/aot-pe; entry=array_mix ;;
    byte) out=build/aot-byte; entry=ascii_fold_sum; common+=(-DCHECK_BYTE_LEAF) ;;
    *) printf 'Usage: %s [array|byte]\n' "$0" >&2; exit 2 ;;
esac
mkdir -p "$out"

clang --target=x86_64-pc-windows-msvc -c "tools/aot/$entry.S" -o "$out/$entry.obj"
lld-link /nodefaultlib "/entry:$entry" /subsystem:console /fixed \
    "/out:$out/$entry.exe" "$out/$entry.obj"
python3 -B scripts/aot_pe_leaf.py "$out/$entry.exe" "$out/lifted.c" "$out/guest.bin"
clang "${common[@]}" -DGUEST_X86 -o "$out/check-x86"
aarch64-linux-gnu-gcc "${common[@]}" -static "$out/lifted.c" -o "$out/check-arm64"
"$out/check-x86" "$out/guest.bin" > "$out/x86.txt"
qemu-aarch64 "$out/check-arm64" > "$out/arm64.txt"
cmp "$out/x86.txt" "$out/arm64.txt"
printf 'Matched %s x86-64 and ARM64 cases\n' "$(wc -l < "$out/x86.txt")"
sha256sum "$out/x86.txt"
if [[ -n "${ANDROID_NDK_ROOT:-}" ]]; then
    ndk_clang="$ANDROID_NDK_ROOT/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
    "$ndk_clang" "${common[@]}" "$out/lifted.c" -o "$out/check-android-arm64"
fi
if [[ -n "${LLVM_MINGW_ROOT:-}" ]]; then
    mingw="$LLVM_MINGW_ROOT/bin"
    ec_clang="$mingw/arm64ec-w64-mingw32-clang"
    "$ec_clang" "${common[@]}" "$out/lifted.c" -o "$out/check-arm64ec.exe"
    "$ec_clang" -O2 -Wall -Wextra -Werror -shared tools/aot/export_leaf.c \
        "$out/lifted.c" -o "$out/aot-leaf-arm64ec.dll"
    "$mingw/llvm-readobj" --file-headers --coff-load-config --coff-exports \
        "$out/aot-leaf-arm64ec.dll" > "$out/arm64ec-dll.txt"
    rg -q 'IMAGE_FILE_MACHINE_ARM64EC' "$out/arm64ec-dll.txt"
    rg -q 'CHPEMetadata \[' "$out/arm64ec-dll.txt"
    rg -q 'Name: aot_leaf$' "$out/arm64ec-dll.txt"
    awk 'BEGIN { print "static const uint64_t reference[] = {" }
         { printf "    UINT64_C(0x%s),\n", $2 }
         END { print "};" }' "$out/x86.txt" > "$out/reference.h"
    "$mingw/x86_64-w64-mingw32-clang" "${common[@]}" -I"$out" -DCHECK_WINDOWS_DLL \
        -o "$out/check-mixed-x64.exe"
    if [[ "$entry" == ascii_fold_sum ]]; then
        printf 'EXPORTS\n    aot_leaf=%s\n' "$entry" > "$out/aot-leaf-x64.def"
        "$mingw/x86_64-w64-mingw32-clang" -O2 -shared "tools/aot/$entry.S" \
            "$out/aot-leaf-x64.def" -o "$out/aot-leaf-x64.dll"
        "$mingw/llvm-readobj" --file-headers --coff-exports "$out/aot-leaf-x64.dll" > "$out/x64-dll.txt"
        rg -q 'IMAGE_FILE_MACHINE_AMD64' "$out/x64-dll.txt"
        rg -q 'Name: aot_leaf$' "$out/x64-dll.txt"
    fi
fi
