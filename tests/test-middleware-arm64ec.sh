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
    "$toolchain/llvm-readobj" --file-header "$path" | grep -E 'Machine: IMAGE_FILE_MACHINE_ARM64EC'
    exp=$("$toolchain/llvm-readobj" --coff-exports "$path" | grep -c 'Name:' || true)
    echo "Verified $dll (exports=$exp)"
    if [[ $dll == zlib.dll ]]; then
        test "$exp" -eq 94
    else
        test "$exp" -ge 5
    fi
done

echo "=== 3. Host zlib stream and convenience API round trips (ASan+UBSan) ==="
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
static void test_default_stream_allocators(void) {
    Bytef input[] =
        "default stream allocators need to support ordinary incremental use";
    Bytef compressed[256], output[sizeof(input) + 1];
    z_stream compressor = {0};
    z_stream decompressor = {0};

    assert(deflateInit(&compressor, Z_DEFAULT_COMPRESSION) == Z_OK);
    assert(compressor.zalloc != Z_NULL && compressor.zfree != Z_NULL);
    compressor.next_in = input;
    compressor.avail_in = sizeof(input) / 2;
    compressor.next_out = compressed;
    compressor.avail_out = sizeof(compressed);
    assert(deflate(&compressor, Z_NO_FLUSH) == Z_OK);
    assert(compressor.avail_in == 0);
    compressor.avail_in = sizeof(input) - sizeof(input) / 2;
    assert(deflate(&compressor, Z_FINISH) == Z_STREAM_END);
    uInt compressed_size = (uInt)compressor.total_out;
    assert(deflateEnd(&compressor) == Z_OK);

    assert(inflateInit(&decompressor) == Z_OK);
    assert(decompressor.zalloc != Z_NULL && decompressor.zfree != Z_NULL);
    decompressor.next_in = compressed;
    decompressor.avail_in = compressed_size / 2;
    decompressor.next_out = output;
    decompressor.avail_out = sizeof(output);
    assert(inflate(&decompressor, Z_NO_FLUSH) == Z_OK);
    assert(decompressor.avail_in == 0);
    decompressor.avail_in = compressed_size - compressed_size / 2;
    assert(inflate(&decompressor, Z_NO_FLUSH) == Z_STREAM_END);
    assert(decompressor.total_out == sizeof(input));
    assert(memcmp(input, output, sizeof(input)) == 0);
    assert(inflateEnd(&decompressor) == Z_OK);
    puts("ZLIB_DEFAULT_STREAM_ALLOCATORS=PASS");
}

int main(void) {
    test_default_stream_allocators();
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
clang -O1 -g -fsanitize=address,undefined -I"$zlib_dir" -I"$root/tools/middleware" -DNO_GZIP \
    "$zlib_dir/adler32.c" "$zlib_dir/crc32.c" "$zlib_dir/deflate.c" \
    "$zlib_dir/inffast.c" "$zlib_dir/inflate.c" "$zlib_dir/inftrees.c" \
    "$zlib_dir/trees.c" "$zlib_dir/zutil.c" tools/middleware/zlib_wrap.c \
    "$work/zlib_test.c" -o "$work/zlib_test"
"$work/zlib_test"
echo "ALL MIDDLEWARE CHECKS PASSED"
