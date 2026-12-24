#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
out=${GST_STRATOS_BUILD:-$PWD/build/gst-stratos}
trace=0
if (( $# )); then
    if [[ $# != 1 || ( $1 != --conversion-trace && $1 != --conversion-meta && $1 != --heap-sample && $1 != --boot-freeze && $1 != --boot-freeze-meta ) ]]; then
        echo "Usage: $0 [--conversion-trace|--conversion-meta|--heap-sample|--boot-freeze|--boot-freeze-meta]" >&2
        exit 2
    fi
    # Never inherit a production output directory for a diagnostic build.
    if [[ $1 == --boot-freeze-meta ]]; then
        trace=5
        out=$PWD/build/gst-stratos-freeze-meta
    elif [[ $1 == --boot-freeze ]]; then
        trace=4
        out=$PWD/build/gst-stratos-freeze
    elif [[ $1 == --heap-sample ]]; then
        trace=3
        out=$PWD/build/gst-stratos-heap
    elif [[ $1 == --conversion-meta ]]; then
        trace=2
        out=$PWD/build/gst-stratos-meta
    else
        trace=1
        out=$PWD/build/gst-stratos-review
    fi
fi
image=${WINLATOR_IMAGEFS:-$PWD/build/wxr/app/src/main/assets/imagefs.tzst}
ndk=${ANDROID_NDK_HOME:-$PWD/build/android-sdk/ndk/27.0.12077973}
cc="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
mkdir -p "$out/sysroot" "$out/profile"
libs=(libgstvideo-1.0.so.0.2601.0 libgstreamer-1.0.so.0.2601.0 libgobject-2.0.so.0.8400.1 libglib-2.0.so.0.8400.1)
# These are the only plugin modules visible to the private H.264 MF test profile.
plugins=(coreelements app typefindfunctions videoparsersbad videoconvertscale playback isomp4 debug deinterlace videofilter)
audio_plugins=(libav asf audioconvert audioresample audioparsers)
args=()
source_file=tools/media/gststratos.c
if (( trace == 4 )); then
    mkdir -p "$out/src/tools/media"
    cp "$source_file" "$out/src/tools/media/"
    patch --batch --forward --fuzz=0 -d "$out/src" -p1 < patches/gstreamer/stratos-boot-freeze.patch
    source_file=build/gst-stratos-freeze/src/tools/media/gststratos.c
    args+=(-Itools/media)
elif (( trace == 5 )); then
    mkdir -p "$out/src/tools/media"
    cp "$source_file" "$out/src/tools/media/"
    patch --batch --forward --fuzz=0 -d "$out/src" -p1 < patches/gstreamer/stratos-boot-freeze.patch
    source_file=build/gst-stratos-freeze-meta/src/tools/media/gststratos.c
    args+=(-DSTRATOS_CONVERSION_META -Itools/media)
elif (( trace == 3 )); then
    mkdir -p "$out/src/tools/media"
    cp "$source_file" "$out/src/tools/media/"
    patch --batch --forward --fuzz=0 -d "$out/src" -p1 < patches/gstreamer/stratos-heap-sample.patch
    source_file=build/gst-stratos-heap/src/tools/media/gststratos.c
    args+=(-DSTRATOS_HEAP_SAMPLE -Itools/media)
fi
if (( trace == 5 )); then
    libs+=(libgstbase-1.0.so.0.2601.0)
    audio_plugins=()
elif (( trace && trace != 4 )); then
    if (( trace >= 2 )); then
        args+=(-DSTRATOS_CONVERSION_META)
    else
        args+=(-DSTRATOS_REVIEW_CONVERSION)
    fi
    libs+=(libgstbase-1.0.so.0.2601.0)
    audio_plugins=()
fi
if (( trace == 4 || trace == 5 )); then
    audio_plugins=()
fi
members=()
for name in "${libs[@]}"; do members+=("usr/lib/$name"); done
for name in "${plugins[@]}" "${audio_plugins[@]}"; do members+=("usr/lib/gstreamer-1.0/libgst$name.so"); done
tar -xf "$image" -C "$out/sysroot" "${members[@]}"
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
        if [[ -f /usr/include/gstreamer-1.0/gst/gst.h && -f /usr/include/gstreamer-1.0/gst/video/gstvideodecoder.h &&
              -f /usr/include/glib-2.0/glib.h && -f /usr/lib/glib-2.0/include/glibconfig.h ]]; then
            gst=(/usr/include/gstreamer-1.0)
            video=(/usr/include/gstreamer-1.0)
            glib=(/usr/include/glib-2.0)
            glibconfig=(/usr/lib/glib-2.0/include)
        else
            echo "Provide GST_ANDROID_SDK_ROOT with GStreamer 1.26 and GLib headers" >&2; exit 1;
        fi
    }
    args+=(-I"${gst[0]}" -I"${video[0]}" -I"${glib[0]}" -I"${glibconfig[0]}")
fi
link=()
for name in "${libs[@]}"; do link+=("$out/sysroot/usr/lib/$name"); done
"$cc" -std=c11 -O2 -fPIC -shared -fvisibility=hidden -Wall -Wextra -Werror \
    -Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384 -Wl,-soname,libgststratos.so \
    "${args[@]}" "$source_file" tools/media/stratos_codec.c "${link[@]}" \
    -lmediandk -ldl -o "$out/libgststratos.so"
for name in "${plugins[@]}"; do cp "$out/sysroot/usr/lib/gstreamer-1.0/libgst$name.so" "$out/profile/"; done
cp "$out/libgststratos.so" "$out/profile/"
chmod u+r "$out/profile/"*.so
if (( trace )); then
    sha256sum "$out/profile/libgststratos.so"
    exit 0
fi
"$cc" -std=c11 -O2 -Wall -Wextra -Werror -Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384 \
    "${args[@]}" tools/media/gst-stratos-ranks.c "${link[@]}" -o "$out/gst-stratos-ranks"
mkdir -p "$out/audio-profile"
for name in "${plugins[@]}" "${audio_plugins[@]}"; do
    cp "$out/sysroot/usr/lib/gstreamer-1.0/libgst$name.so" "$out/audio-profile/"
done
cp "$out/libgststratos.so" "$out/audio-profile/"
sha256sum "$out/libgststratos.so"
