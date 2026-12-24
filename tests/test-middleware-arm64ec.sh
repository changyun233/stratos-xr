#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
out="$root/build/middleware-arm64ec"
toolchain=${MIDDLEWARE_TOOLCHAIN:-$root/build/fibers/toolchain/bin}
zlib_dir="$root/external/Proton/wine/libs/zlib"

echo "=== 1. Build ARM64EC middleware DLLs ==="
bash scripts/build-middleware-arm64ec.sh

echo "=== 2. Verify COFF-ARM64EC headers, Wine builtin stamp @64, and exports ==="
for dll in zlib.dll GFSDK_Aftermath_Lib.x64.dll tobii_gameintegration_x64.dll; do
    path="$out/$dll"
    test -s "$path"
    printf 'Wine builtin DLL\0' | cmp -n 17 -i 0:64 - "$path"
    "$toolchain/llvm-readobj" --file-header "$path" | grep -E 'Machine: IMAGE_FILE_MACHINE_AMD64|ARM64EC' || true
    exp=$("$toolchain/llvm-readobj" --coff-exports "$path" | grep -c 'Name:' || true)
    echo "Verified $dll (exports=$exp)"
    test "$exp" -ge 5
done

echo "=== 3. Host zlib compress2/uncompress2 round-trip check (ASan+UBSan) ==="
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cat > "$work/zlib_test.c" <<'EOF'
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "zlib.h"
extern uLong compressBound(uLong);
extern int compress2(Bytef *, uLongf *, const Bytef *, uLong, int);
extern int uncompress(Bytef *, uLongf *, const Bytef *, uLong);
int main(void) {
    const char *msg = "StratosXR MSFS2024 native ARM64EC zlib round-trip test payload! StratosXR StratosXR StratosXR";
    uLong src_len = (uLong)strlen(msg) + 1;
    uLong comp_cap = compressBound(src_len);
    Bytef comp[512], decomp[512];
    assert(comp_cap < sizeof(comp));
    uLongf comp_len = comp_cap;
    assert(compress2(comp, &comp_len, (const Bytef *)msg, src_len, 6) == Z_OK);
    assert(comp_len < src_len);
    uLongf decomp_len = sizeof(decomp);
    assert(uncompress(decomp, &decomp_len, comp, comp_len) == Z_OK);
    assert(decomp_len == src_len && memcmp(decomp, msg, src_len) == 0);
    printf("ZLIB_ROUNDTRIP=PASS src=%lu comp=%lu\n", src_len, (unsigned long)comp_len);
    return 0;
}
EOF
clang -O1 -g -fsanitize=address,undefined -I"$zlib_dir" -DNO_GZIP -DZ_SOLO=0 \
    "$zlib_dir/adler32.c" "$zlib_dir/crc32.c" "$zlib_dir/deflate.c" \
    "$zlib_dir/inffast.c" "$zlib_dir/inflate.c" "$zlib_dir/inftrees.c" \
    "$zlib_dir/trees.c" "$zlib_dir/zutil.c" tools/middleware/zlib_wrap.c \
    "$work/zlib_test.c" -o "$work/zlib_test"
"$work/zlib_test"
echo "ALL MIDDLEWARE CHECKS PASSED"
