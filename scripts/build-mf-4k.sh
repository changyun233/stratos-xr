#!/usr/bin/env bash
# Local cross-build and synthetic raw test pattern encode. No device or game input.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
root=$PWD
src=$root/tools/media/mf4k
libs=$root/build/gst-audio-only/sysroot/usr/lib
ndk=${ANDROID_NDK_HOME:-$root/build/android-sdk/ndk/27.0.12077973}
cc="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
if [[ -n ${GST_ANDROID_SDK_ROOT:-} ]]; then
    inc=(-I"$GST_ANDROID_SDK_ROOT/include/gstreamer-1.0" -I"$GST_ANDROID_SDK_ROOT/include/glib-2.0"
         -I"$GST_ANDROID_SDK_ROOT/lib/glib-2.0/include")
else
    cache=${RATTLER_PACKAGE_CACHE:-$HOME/.cache/rattler/cache/pkgs}
    g=("$cache"/gstreamer-1.26.10-*/include/gstreamer-1.0)
    l=("$cache"/glib-2.80.3-*/include/glib-2.0)
    c=("$cache"/glib-2.80.3-*/lib/glib-2.0/include)
    inc=(-I"${g[0]}" -I"${l[0]}" -I"${c[0]}")
fi
mkdir -p build/mf-4k-private
cd "$(mktemp -d build/mf-4k-private/run.XXXXXX)"
"$root/build/fibers/toolchain/bin/x86_64-w64-mingw32-clang" -std=c11 -O2 -Wall -Wextra -Werror \
    -Wl,--no-insert-timestamp "$src/probe.c" -o MF4KProbe.exe -lmfreadwrite -lmfplat -lmfuuid -lole32 -luuid
"$cc" -std=c11 -O2 -Wall -Wextra -Werror -fPIC -shared -Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384 \
    "${inc[@]}" "$src/caps.c" "$libs"/libgstbase-1.0.so.* "$libs"/libgstreamer-1.0.so.* \
    "$libs"/libgobject-2.0.so.* "$libs"/libglib-2.0.so.* -o libgstmf4kcaps.so
ffmpeg -nostdin -hide_banner -loglevel error -n -f lavfi -i testsrc2=size=3840x2160:rate=30 \
    -an -vf setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709 \
    -frames:v 180 -c:v libx264 -threads 4 -preset veryfast -pix_fmt yuv420p -crf 20 \
    -x264-params colorprim=bt709:transfer=bt709:colormatrix=bt709 -bf 2 -g 30 \
    -color_primaries bt709 -colorspace bt709 -color_trc bt709 -color_range tv -movflags +faststart sample.mp4
python3 -I "$src/verify.py" >&2
cp "$src/inside.sh" "$root/tools/media/audio-only/run-strict.sh" .
sha256sum MF4KProbe.exe sample.mp4 libgstmf4kcaps.so inside.sh run-strict.sh > manifest.sha256
pwd
