#!/usr/bin/env bash
# Build native ARM64EC middleware DLLs (-O3 -mtune=oryon-1) into build/middleware-arm64ec/.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
toolchain=${MIDDLEWARE_TOOLCHAIN:-$root/build/fibers/toolchain/bin}
cc="$toolchain/arm64ec-w64-mingw32-clang"
out="$root/build/middleware-arm64ec"
zlib_dir="$root/external/Proton/wine/libs/zlib"

[[ -x "$cc" ]] || { echo "Missing ARM64EC clang at $cc" >&2; exit 1; }
[[ -f "$zlib_dir/inflate.c" ]] || { echo "Missing Wine zlib sources at $zlib_dir" >&2; exit 1; }
mkdir -p "$out"

common_flags=(-O3 -mtune=oryon-1 -shared -Wl,--no-insert-timestamp)

# 1. zlib.dll (full ARM64EC zlib built from Wine's pinned libs/zlib + compress/uncompress wrappers)
zlib_srcs=(
    "$zlib_dir/adler32.c" "$zlib_dir/crc32.c" "$zlib_dir/deflate.c"
    "$zlib_dir/inffast.c" "$zlib_dir/inflate.c" "$zlib_dir/inftrees.c"
    "$zlib_dir/trees.c" "$zlib_dir/zutil.c"
    "$root/tools/middleware/zlib_wrap.c"
)
"$cc" "${common_flags[@]}" -I"$zlib_dir" -I"$root/tools/middleware" -DNO_GZIP \
    "${zlib_srcs[@]}" "$root/tools/middleware/zlib.def" \
    -o "$out/zlib.dll"
printf 'Wine builtin DLL\000' | dd of="$out/zlib.dll" bs=1 seek=64 conv=notrunc status=none

# 2. GFSDK_Aftermath_Lib.x64.dll (NVIDIA crash telemetry no-op stub)
"$cc" "${common_flags[@]}" -Wall -Wextra -Werror \
    "$root/tools/middleware/aftermath_stub.c" "$root/tools/middleware/aftermath_stub.def" \
    -o "$out/GFSDK_Aftermath_Lib.x64.dll"
printf 'Wine builtin DLL\000' | dd of="$out/GFSDK_Aftermath_Lib.x64.dll" bs=1 seek=64 conv=notrunc status=none

# 3. tobii_gameintegration_x64.dll (desktop Tobii USB eye tracker no-op stub)
"$cc" "${common_flags[@]}" -Wall -Wextra -Werror \
    "$root/tools/middleware/tobii_stub.c" "$root/tools/middleware/tobii_stub.def" \
    -o "$out/tobii_gameintegration_x64.dll"
printf 'Wine builtin DLL\000' | dd of="$out/tobii_gameintegration_x64.dll" bs=1 seek=64 conv=notrunc status=none

(cd "$out" && sha256sum zlib.dll GFSDK_Aftermath_Lib.x64.dll tobii_gameintegration_x64.dll > sha256.txt && cat sha256.txt)
