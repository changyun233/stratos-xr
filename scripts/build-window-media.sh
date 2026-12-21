#!/usr/bin/env bash
# Build an isolated ARM64X mfmediaengine.dll using the prepared Wine PE tree.
set -euo pipefail
cd "$(dirname "$0")/.."
base=$(readlink -f build/fibers/current)
export PATH="$PWD/build/fibers/toolchain/bin:$PATH"
rev=957ac7cfa4f533fe995b3cccdddf9646b25f16f0
src=dlls/mfmediaengine/main.c
if [[ ! -f "$base/wine-build/Makefile" || ! -x build/fibers/toolchain/bin/arm64ec-w64-mingw32-clang ]] ||
   ! git -C external/Proton/wine show "$rev:$src" | cmp -s - "$base/wine-src/$src"; then
    echo 'Run scripts/build-arm64ec.sh first with the pinned Proton Wine sources.' >&2
    exit 1
fi
mkdir -p build/mf
out=$(mktemp -d "$PWD/build/mf/window-XXXXXXXX")
cp -a --reflink=auto "$base/wine-src" "$base/wine-build" "$out/"
patch --batch --fuzz=0 -d "$out/wine-src" -p1 < patches/wine/window-media-shutdown.patch
target=dlls/mfmediaengine/aarch64-windows/mfmediaengine.dll
make -C "$out/wine-build" -j"${JOBS:-8}" "$target"
dll="$out/wine-build/$target"
printf 'Wine builtin DLL\0' | cmp -n 17 -i 0:64 - "$dll"
llvm-objdump -f "$dll" | grep -F 'file format coff-arm64x'
ln -s "wine-build/$target" "$out/mfmediaengine.dll"
ln -sfnT "${out##*/}" build/mf/window-current
sha256sum build/mf/window-current/mfmediaengine.dll
