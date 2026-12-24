#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
out=build/aot-inflate
mkdir -p "$out"
bin=${LLVM_MINGW_ROOT:-$PWD/build/fibers/toolchain}/bin
z=external/Proton/wine/libs/zlib
src=("$z"/{adler32,crc32,deflate,inffast,inflate,inftrees,trees,zutil}.c tools/middleware/zlib_wrap.c tools/middleware/zlib.def)
for arch in x86_64 arm64ec; do
    tune=()
    if [[ $arch == arm64ec ]]; then tune=(-mtune=oryon-1); fi
    "$bin/$arch-w64-mingw32-clang" -O3 -shared -Wl,--no-insert-timestamp "${tune[@]}" \
        -I"$z" -Itools/middleware -DNO_GZIP "${src[@]}" -o "$out/probe-$arch.dll"
done
"$bin/x86_64-w64-mingw32-clang" -O2 -std=c11 -Wall -Wextra -Werror -I"$z" \
    tools/aot/bench_inflate.c -o "$out/check-inflate.exe"
cp "$out/check-inflate.exe" "$out/bench-inflate.exe"
