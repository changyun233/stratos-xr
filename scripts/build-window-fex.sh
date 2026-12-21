#!/usr/bin/env bash
# Build a separate PE emulator from the prepared FEX 2610 / Highball tree.
set -euo pipefail
cd "$(dirname "$0")/../build/fibers"
src=$(readlink -f current/fex-src)
flags=()
case ${1:-reuse} in
    reuse) patch=window-debug-buffer.patch; link=window-current ;;
    view) patch=arm64ec-foz-view.patch; link=view-current ;;
    view-tuned)
        patch=arm64ec-foz-view.patch; link=view-tuned-current
        # Schedule the emulator for Oryon. Do not change the target ISA.
        flags=(-DCMAKE_C_FLAGS=-mtune=oryon-1 -DCMAKE_CXX_FLAGS=-mtune=oryon-1)
        ;;
    *) echo 'Usage: scripts/build-window-fex.sh [reuse|view|view-tuned]' >&2; exit 2 ;;
esac
patch=$PWD/../../patches/fex/$patch
if [[ ! -f "$src/Source/Windows/ARM64EC/Module.cpp" ]] ||
   [[ $(git -C "$src" rev-parse HEAD) != 14c92681f4d62cf84d901460e0358de09c8847a7 ]] ||
   ! grep -q 'BOOL CurrentX64DebugContext' "$src/Source/Windows/ARM64EC/Module.cpp"; then
    echo "Run scripts/build-arm64ec.sh first." >&2
    exit 1
fi
export PATH="$PWD/toolchain/bin:$PATH"
out=$(mktemp -d "$PWD/window-XXXXXXXX")
cp -a "$src" "$out/fex-src"
git -C "$out/fex-src" apply "$patch"
cd "$out"
cmake -G Ninja -S fex-src -B fexbuild -DCMAKE_TOOLCHAIN_FILE="$out/fex-src/Data/CMake/toolchain_mingw.cmake" \
    -DMINGW_TRIPLE=arm64ec-w64-mingw32 -DCMAKE_BUILD_TYPE=Release -DENABLE_LTO=False -DBUILD_TESTING=OFF \
    -DENABLE_ASSERTIONS=OFF -DBUILD_FEXCONFIG=OFF -DTUNE_CPU=generic -DTUNE_ARCH=generic "${flags[@]}"
ninja -j"${JOBS:-8}" -C fexbuild arm64ecfex
if [[ $link == view-tuned-current ]]; then
    grep -q -- '-mtune=oryon-1' fexbuild/build.ninja
fi
printf 'Wine builtin DLL\0' | cmp -n 17 -i 0:64 - fexbuild/Bin/libarm64ecfex.dll
ln -sfnT "${out##*/}" "../$link"
