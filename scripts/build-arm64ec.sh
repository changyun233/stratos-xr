#!/usr/bin/env bash
# Build only the PE side. Retain the WXR Bionic Unix libraries and wineserver.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
wine=$root/external/Proton/wine
wine_rev=957ac7cfa4f533fe995b3cccdddf9646b25f16f0
if [[ ! -e $wine/.git || $(git -C "$wine" rev-parse HEAD) != "$wine_rev" ]]; then
    echo "Expected Proton's pinned Wine tree. Run ./scripts/sync-submodules.sh --with-wine" >&2
    exit 1
fi
mkdir -p build/fibers
cd build/fibers
jobs=${JOBS:-8}
fetch_checked() {
    if [[ ! -f $1 ]]; then
        curl --fail --location --retry 3 --proto '=https' --proto-redir '=https' -o "$1.part" "$3"
        echo "$2  $1.part" | sha256sum -c -
        mv "$1.part" "$1"
    else
        echo "$2  $1" | sha256sum -c -
    fi
}
hb=d9cc7a70291a0d1b12af54532e5b85d39a4cdff5
fetch_checked highball-pinned.tgz 7154d26b1399584970bd17393eebf7fdff36e62e882e6eb94d560de71c0bd1e2 \
    "https://codeload.github.com/gauthierpiarrette/highball-engine/tar.gz/$hb"
fetch_checked llvm.tar.xz bb7bb7654b33d5aa8712acb837c963b2e0c56352560c76105270a3268c665c21 \
    'https://github.com/mstorsjo/llvm-mingw/releases/download/20260922/llvm-mingw-20260922-ucrt-ubuntu-22.04-x86_64.tar.xz'
tar -xzf highball-pinned.tgz
if [[ ! -x toolchain/bin/arm64ec-w64-mingw32-clang ]]; then
    mkdir -p toolchain
    tar -xf llvm.tar.xz --strip-components=1 -C toolchain
fi
export PATH="$PWD/toolchain/bin:$PATH"
if [[ ! -d fex-upstream ]]; then
    git clone --depth 1 --branch FEX-2610 https://github.com/FEX-Emu/FEX.git fex-upstream
fi
[[ $(git -C fex-upstream rev-parse HEAD) == 14c92681f4d62cf84d901460e0358de09c8847a7 ]]
# These six dependencies belong only to FEX. Never recurse into Proton.
git -C fex-upstream submodule update --init --depth 1 -- External/{fmt,range-v3,rpmalloc,unordered_dense,xxhash} Source/Common/cpp-optparse
# Fresh build directory per patch revision, keeping earlier test builds available.
rev=$(sha256sum "$root"/patches/arm64ec/*.patch "$root/scripts/build-arm64ec.sh" | sha256sum | cut -c1-12)
out="$PWD/pe-$rev"
mkdir -p "$out"
if [[ ! -f $out/prepared ]]; then
    cp -a fex-upstream/. "$out/fex-src"
    for patch in highball-engine-"$hb"/fex/patches/{000[1-9],001[0-7]}-*.patch; do
        git -C "$out/fex-src" apply "$PWD/$patch"
    done
    patch -d "$out/fex-src" -p1 < "$root/patches/arm64ec/fex-current-thread.patch"
    mkdir -p "$out/wine-src"
    git -C "$wine" archive "$wine_rev" | tar -xf - -C "$out/wine-src"
    (
        cd "$out/wine-src"
        patch -p1 < "$root/patches/arm64ec/wine-current-thread.patch"
        tools/make_requests
        tools/make_specfiles
        autoreconf -if
        XDG_CACHE_HOME="$out/.cache" dlls/winevulkan/make_vulkan -x vk.xml -X video.xml
    )
    touch "$out/prepared"
fi
cd "$out"
cmake -G Ninja -S fex-src -B fexbuild -DCMAKE_TOOLCHAIN_FILE="$PWD/fex-src/Data/CMake/toolchain_mingw.cmake" \
    -DMINGW_TRIPLE=arm64ec-w64-mingw32 -DCMAKE_BUILD_TYPE=Release -DENABLE_LTO=False -DBUILD_TESTING=OFF \
    -DENABLE_ASSERTIONS=OFF -DBUILD_FEXCONFIG=OFF -DTUNE_CPU=generic -DTUNE_ARCH=generic
ninja -j"$jobs" -C fexbuild arm64ecfex
mkdir -p wine-build
(
    cd wine-build
    ../wine-src/configure --enable-archs=aarch64,arm64ec --disable-tests --without-x --without-wayland \
        --without-freetype --without-fontconfig --without-alsa --without-pulse --without-gstreamer \
        --without-cups --without-dbus --without-opengl --without-vulkan --disable-win16
    make -j"$jobs" dlls/ntdll/aarch64-windows/ntdll.dll
)
ln -sfnT "pe-$rev" "$root/build/fibers/current"
