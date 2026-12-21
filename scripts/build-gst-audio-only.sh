#!/usr/bin/env bash
# Build a private GStreamer libav audio decoder module against the Winlator Bionic libraries.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
out=${GST_AUDIO_ONLY_BUILD:-$root/build/gst-audio-only}
mkdir -p "$out"
out=$(realpath "$out")
cd "$out"
here="$root/tools/media/audio-only"
cache=${GST_AUDIO_SOURCE_CACHE:-$out/downloads}
mkdir -p "$cache" sysroot ffcfg profile
fetch() {
    local url=$1 sha=$2 file="$cache/${1##*/}" tmp
    if [[ ! -f "$file" ]]; then
        tmp=$(mktemp "$file.XXXXXX")
        if ! curl -fsSL --max-time 120 "$url" -o "$tmp" ||
           ! echo "$sha  $tmp" | sha256sum -c - >/dev/null; then
            rm -f "$tmp"
            return 1
        fi
        mv "$tmp" "$file"
    fi
    echo "$sha  $file" | sha256sum -c -
    tar -xf "$file" -C "$out"
}
fetch https://gstreamer.freedesktop.org/src/gst-libav/gst-libav-1.26.1.tar.xz \
    350a20b45b6655b6e10265430bdfbb3c436a96e9611b79caabef8f10abe570ea
fetch https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz \
    733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1

ndk=${ANDROID_NDK_HOME:-$root/build/android-sdk/ndk/27.0.12077973}
bin="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
cc="$bin/aarch64-linux-android28-clang"
ff="$out/ffmpeg-7.1.1"
gst="$out/gst-libav-1.26.1/ext/libav"
if [[ -n ${GST_ANDROID_SDK_ROOT:-} ]]; then
    inc=(-I"$GST_ANDROID_SDK_ROOT/include/gstreamer-1.0" -I"$GST_ANDROID_SDK_ROOT/include/glib-2.0"
         -I"$GST_ANDROID_SDK_ROOT/lib/glib-2.0/include")
else
    headers=${RATTLER_PACKAGE_CACHE:-$HOME/.cache/rattler/cache/pkgs}
    gst_inc=("$headers"/gstreamer-1.26.10-*/include/gstreamer-1.0)
    base_inc=("$headers"/gst-plugins-base-1.26.10-*/include/gstreamer-1.0)
    glib_inc=("$headers"/glib-2.80.3-*/include/glib-2.0)
    glib_cfg=("$headers"/glib-2.80.3-*/lib/glib-2.0/include)
    [[ -f "${gst_inc[0]}/gst/gst.h" && -f "${base_inc[0]}/gst/audio/gstaudiodecoder.h" &&
       -f "${glib_inc[0]}/glib.h" && -f "${glib_cfg[0]}/glibconfig.h" ]] || {
        echo "Supply GST_ANDROID_SDK_ROOT with GStreamer 1.26 and GLib headers" >&2; exit 1;
    }
    inc=(-I"${gst_inc[0]}" -I"${base_inc[0]}" -I"${glib_inc[0]}" -I"${glib_cfg[0]}")
fi
if [[ ! -f ffcfg/libavutil/avconfig.h ]]; then
    (cd ffcfg && "$ff/configure" --arch=aarch64 --target-os=android --enable-cross-compile \
         --cc="$cc" --disable-all --disable-autodetect --disable-asm --disable-doc >configure.log)
fi
image=${WINLATOR_IMAGEFS:-$root/build/wxr/app/src/main/assets/imagefs.tzst}
libs=(libgstaudio-1.0.so.0.2601.0 libgstvideo-1.0.so.0.2601.0 libgstbase-1.0.so.0.2601.0
      libgstpbutils-1.0.so.0.2601.0 libgstreamer-1.0.so.0.2601.0
      libgobject-2.0.so.0.8400.1 libglib-2.0.so.0.8400.1 libavcodec.so.61.19.101 libavutil.so.59.39.100)
modules=(coreelements app playback isomp4 typefindfunctions videoparsersbad videoconvertscale
         debug deinterlace videofilter asf audioconvert audioresample audioparsers)
members=(); link=()
for lib in "${libs[@]}"; do members+=("usr/lib/$lib"); link+=("$out/sysroot/usr/lib/$lib"); done
for m in "${modules[@]}"; do members+=("usr/lib/gstreamer-1.0/libgst$m.so"); done
tar -xf "$image" -C sysroot "${members[@]}"

"$cc" -fPIC -shared -O2 -fno-strict-aliasing -ffunction-sections -fdata-sections -fvisibility=hidden -Wno-deprecated-declarations \
    -Wl,-z,defs,-z,now,-z,nodelete,-z,relro,--gc-sections,-z,max-page-size=16384,-soname,libgststratosavaudio.so \
    -DPACKAGE='"stratos-xr"' -DHAVE_UNISTD_H=1 -I"$gst" -I"$ff" -I"$out/ffcfg" "${inc[@]}" \
    "$here/audio-entry.c" "$gst/gstavauddec.c" "$gst/gstavcodecmap.c" "$gst/gstavutils.c" \
    "${link[@]}" -lm -o "$out/libgststratosavaudio.so"
"$cc" -std=c11 -O2 -Wall -Wextra -Werror -Wl,-z,defs,-z,now,-z,relro,-z,max-page-size=16384 \
    "${inc[@]}" "$here/strict-check.c" "${link[@]}" -o "$out/strict-check"

hw=${GST_HARDWARE_PLUGIN:-$root/build/gst-stratos/libgststratos.so}
if [[ ! -f "$hw" ]]; then
    [[ -z ${GST_HARDWARE_PLUGIN:-} ]] || { echo "Missing hardware module: $hw" >&2; exit 1; }
    "$root/scripts/build-gst-stratos.sh"
fi
for m in "${modules[@]}"; do cp "$out/sysroot/usr/lib/gstreamer-1.0/libgst$m.so" "$out/profile/"; done
cp "$hw" "$out/profile/libgststratos.so"
cp "$out/libgststratosavaudio.so" "$out/profile/"
cp "$here/run-strict.sh" "$out/run-strict.sh"
sha256sum "$out/libgststratosavaudio.so" "$out/strict-check"
