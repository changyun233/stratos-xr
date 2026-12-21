#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
root=$(cd ../../.. && pwd)
bin=$root/build/color-speed
mkdir -p "$bin"
out=${GST_STRATOS_BUILD:-$root/build/gst-stratos}
ndk=${ANDROID_NDK_HOME:-$root/build/android-sdk/ndk/27.0.12077973}
cc="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
libs=(libgstvideo-1.0.so.0.2601.0 libgstreamer-1.0.so.0.2601.0 libgobject-2.0.so.0.8400.1 libglib-2.0.so.0.8400.1)
args=()
if [[ -n ${GST_ANDROID_SDK_ROOT:-} ]]; then
    args+=(-I"$GST_ANDROID_SDK_ROOT/include/gstreamer-1.0" -I"$GST_ANDROID_SDK_ROOT/include/glib-2.0"
           -I"$GST_ANDROID_SDK_ROOT/lib/glib-2.0/include")
else
    # Cached upstream 1.26 headers. Public data layouts here are LP64 LE.
    # The linker below uses the target image's Bionic .so files exclusively.
    cache=${RATTLER_PACKAGE_CACHE:-$HOME/.cache/rattler/cache/pkgs}
    gst=("$cache"/gstreamer-1.26.10-*/include/gstreamer-1.0)
    video=("$cache"/gst-plugins-base-1.26.10-*/include/gstreamer-1.0)
    glib=("$cache"/glib-2.80.3-*/include/glib-2.0)
    glibconfig=("$cache"/glib-2.80.3-*/lib/glib-2.0/include)
    [[ -f "${gst[0]}/gst/gst.h" && -f "${video[0]}/gst/video/gstvideodecoder.h" &&
       -f "${glib[0]}/glib.h" && -f "${glibconfig[0]}/glibconfig.h" ]] || {
        echo "Provide GST_ANDROID_SDK_ROOT with GStreamer 1.26 and GLib headers" >&2; exit 1;
    }
    args+=(-I"${gst[0]}" -I"${video[0]}" -I"${glib[0]}" -I"${glibconfig[0]}")
fi
link=()
for name in "${libs[@]}"; do link+=("$out/sysroot/usr/lib/$name"); done

"$cc" -std=c11 -O3 -Wall -Wextra -Werror -Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384 \
    "${args[@]}" color.c "${link[@]}" -o "$bin/color-speed"
sha256sum "$bin/color-speed" "$out/sysroot/usr/lib/libgstvideo-1.0.so.0.2601.0"
