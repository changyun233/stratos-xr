#!/usr/bin/env bash
# Raw video only. No device access, decoder or media files.
set -euo pipefail
cd "$(dirname "$0")"
root=$(cd ../../.. && pwd)
out=$root/build/color-filter
archive=${1:-$root/build/color-speed/gst-plugins-base-1.26.1.tar.xz}
digest=659553636f84dcf388cad5cf6530e02b0b2d3dc450e76199287ba9db6a6c5226
[[ -f "$archive" && $(sha256sum <"$archive" | cut -d' ' -f1) == "$digest" ]] ||
    { echo 'Provide verified gst-plugins-base-1.26.1.tar.xz as the first argument' >&2; exit 2; }
mkdir -p "$out"
work=$(mktemp -d "$out/src.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
tar -xf "$archive" -C "$work" --strip-components=1 gst-plugins-base-1.26.1/gst/videoconvertscale
patch --directory="$work" --batch --forward --fuzz=0 -p1 <"$root/patches/gstreamer/raw-color.patch"
src=$work/gst/videoconvertscale
defs=('-DVERSION="1.26.1"' '-DPACKAGE="gst-plugins-base"' '-DGST_LICENSE="LGPL"'
      '-DGST_PACKAGE_NAME="Stratos raw color"' '-DGST_PACKAGE_ORIGIN="https://gstreamer.freedesktop.org/"')
files=("$src/"{gstvideoconvert,gstvideoconvertscale,gstvideoconvertscaleplugin,gstvideoscale}.c)
ndk=${ANDROID_NDK_HOME:-$root/build/android-sdk/ndk/27.0.12077973}
cc="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
libdir=${GST_STRATOS_BUILD:-$root/build/gst-stratos-meta}/sysroot/usr/lib
libs=(libgstvideo-1.0.so.0.2601.0 libgstbase-1.0.so.0.2601.0 libgstreamer-1.0.so.0.2601.0
      libgobject-2.0.so.0.8400.1 libglib-2.0.so.0.8400.1)
link=()
for name in "${libs[@]}"; do link+=("$libdir/$name"); done
[[ $(sha256sum <"${link[0]}" | cut -d' ' -f1) == f533625da2962f8231248b4da15ba70fb6274de45d6d79053456119a4036a239 ]]
args=(-ffile-prefix-map="$work"=. -I"$work" -std=gnu11 -O3 -fvisibility=hidden -Wall -Werror -I. -I../color-vulkan -I"$root/build/color-vulkan")
if [[ -n ${GST_ANDROID_SDK_ROOT:-} ]]; then
    args+=(-I"$GST_ANDROID_SDK_ROOT/include/gstreamer-1.0" -I"$GST_ANDROID_SDK_ROOT/include/glib-2.0"
           -I"$GST_ANDROID_SDK_ROOT/lib/glib-2.0/include")
else
    cache=${RATTLER_PACKAGE_CACHE:-$HOME/.cache/rattler/cache/pkgs}
    gst=("$cache"/gstreamer-1.26.10-*/include/gstreamer-1.0)
    video=("$cache"/gst-plugins-base-1.26.10-*/include/gstreamer-1.0)
    glib=("$cache"/glib-2.80.3-*/include/glib-2.0)
    config=("$cache"/glib-2.80.3-*/lib/glib-2.0/include)
    args+=(-I"${gst[0]}" -I"${video[0]}" -I"${glib[0]}" -I"${config[0]}")
fi
flags=(-Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384)
"$cc" "${args[@]}" "${defs[@]}" -fPIC -fsyntax-only "${files[@]}"
../color-vulkan/build.sh
plugin=libgstvideoconvertscale.so
"$cc" "${args[@]}" -Wextra check.c "${link[@]}" "${flags[@]}" -o "$work/check"
publish() {
    local dir=$out/$1
    shift
    mkdir -p "$dir"
    "$cc" "${args[@]}" "${defs[@]}" "$@" -fPIC -shared "${files[@]}" ../color-vulkan/gpu.c \
        "${link[@]}" -lm -lvulkan "${flags[@]}" -Wl,-soname,"$plugin" -o "$work/$plugin"
    mv "$work/$plugin" "$dir/$plugin"
    sha256sum "$dir/$plugin"
}
publish serial
glslc --target-env=vulkan1.0 -O -I ../color-vulkan -DSTRATOS_GST_8 ../color-vulkan/color.comp -o "$work/auto.spv"
spirv-val --target-env vulkan1.0 "$work/auto.spv"
python3 - "$work" <<'PYTHON'
import struct
import sys
from pathlib import Path
out = Path(sys.argv[1])
words = [f"0x{w:08x}u" for w, in struct.iter_unpack("<I", (out / "auto.spv").read_bytes())]
(out / "shader.h").write_text("static const uint32_t shader[] = {\n" + ",\n".join(words) + "\n};\n")
PYTHON
publish auto -DSTRATOS_GST_8
mv "$work/check" "$out"
sha256sum "$out/check"
