#!/usr/bin/env bash
# Run after scripts/build-gst-audio-only.sh. Only synthetic/public audio is decoded.
set -euo pipefail
root=$(cd "$(dirname "$0")/../../.." && pwd)
out=${GST_AUDIO_ONLY_BUILD:-$root/build/gst-audio-only}
here="$root/tools/media/audio-only"
gst="$out/gst-libav-1.26.1/ext/libav"
ff="$out/ffmpeg-7.1.1"
prefix="$out/host-ff/install"
mkdir -p "$out/host-ff" "$out/host-check"
if [[ ! -f "$prefix/lib/libavcodec.so.61.19.101" || ! -f "$prefix/.audio-and-reference-7.1.1" ]]; then
    (cd "$out/host-ff"
     "$ff/configure" --prefix="$prefix" --disable-programs --disable-autodetect --disable-doc --disable-asm \
         --disable-everything --disable-avdevice --disable-swscale \
         --disable-swresample --enable-shared --disable-static --enable-decoder=wmav1,wmav2,wmapro,aac,aac_fixed,aac_latm,h264,hevc
     make -s -j"${JOBS:-6}" install && touch "$prefix/.audio-and-reference-7.1.1")
fi
# Reference: unmodified upstream gst-libav, linked to exactly the same FFmpeg library.
export PKG_CONFIG_PATH="$prefix/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export LD_LIBRARY_PATH="$prefix/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
if [[ ! -f "$out/host-reference/ext/libav/libgstlibav.so" ]]; then
    meson setup --wrap-mode=nofallback -Ddoc=disabled -Dtests=disabled \
        "$out/host-reference" "$out/gst-libav-1.26.1"
    ninja -C "$out/host-reference" -j"${JOBS:-6}" ext/libav/libgstlibav.so
fi
read -ra cflags <<< "$(pkg-config --cflags gstreamer-{audio,video,pbutils}-1.0)"
read -ra ldflags <<< "$(pkg-config --libs gstreamer-{audio,video,pbutils}-1.0)"
area=$(mktemp -d "$out/host-check/run.XXXXXX")
trap 'rm -rf "$area"' EXIT
mkdir "$area/plugins" "$area/reference"
cc -shared -fPIC -O2 -fno-strict-aliasing -fvisibility=hidden -ffunction-sections -fdata-sections -Wl,--gc-sections,-z,defs,-z,nodelete \
    -Wno-deprecated-declarations -DPACKAGE='"stratos-xr"' -DHAVE_UNISTD_H=1 \
    -I"$prefix/include" -I"$ff" -I"$gst" "${cflags[@]}" "$here/audio-entry.c" \
    "$gst/gstavauddec.c" "$gst/gstavcodecmap.c" "$gst/gstavutils.c" \
    -L"$prefix/lib" -Wl,-rpath,"$prefix/lib" -lavcodec -lavutil "${ldflags[@]}" -lm -o "$area/plugins/libgststratosavaudio.so"
cc -std=c11 -Wall -Wextra -Werror "$here/strict-check.c" "${cflags[@]}" "${ldflags[@]}" -o "$area/check"
read -ra mockflags <<< "$(pkg-config --cflags --libs gstreamer-check-1.0 gstreamer-video-1.0)"
cc -std=c11 -O2 -fPIC -shared -DGST_STRATOS_FACTORY_TEST "$root/tools/media/gst-stratos-test.c" \
    "${mockflags[@]}" -o "$area/plugins/libgststratos.so"
dir=$(pkg-config --variable=pluginsdir gstreamer-1.0)
for m in coreelements app playback isomp4 typefindfunctions videoparsersbad videoconvertscale debug deinterlace \
         videofilter asf audioconvert audioresample audioparsers; do ln -s "$dir/libgst$m.so" "$area/plugins/"; done
for m in coreelements asf audioparsers; do ln -s "$dir/libgst$m.so" "$area/reference/"; done
ln -s "$out/host-reference/ext/libav/libgstlibav.so" "$area/reference/"
original_env=(env GST_PLUGIN_SYSTEM_PATH_1_0= GST_PLUGIN_PATH_1_0="$area/reference" GST_REGISTRY_1_0="$area/reference.bin")
"${original_env[@]}" gst-inspect-1.0 avdec_h264 >/dev/null
strict_env=(env GST_PLUGIN_SYSTEM_PATH_1_0= GST_PLUGIN_PATH_1_0="$area/plugins" GST_REGISTRY_1_0="$area/strict.bin")
"${strict_env[@]}" "$area/check"
# Unmodified upstream gst-libav provides the reference PCM.
# Both profiles feed identical compressed audio to the same named audio decoder.
for codec in wmav1 wmav2 wmapro aac; do
    format=asf
    demux=asfdemux
    if [[ $codec == aac ]]; then format=adts; demux=aacparse; fi
    if [[ $codec == wmapro ]]; then
        sample="$out/downloads/Beethovens_9th-1_small.wma"
        hash=1d5a3b307d485ec47a6469591f3bc9900ff4576378695d3b777b0ea6f8d40665
        if [[ ! -f "$sample" ]]; then
            curl -fsSL --max-time 120 https://fate-suite.ffmpeg.org/wmapro/Beethovens_9th-1_small.wma -o "$area/sample.wma"
            echo "$hash  $area/sample.wma" | sha256sum -c - >/dev/null
            cp "$area/sample.wma" "$sample"
        fi
        echo "$hash  $sample" | sha256sum -c - >/dev/null
    else
        sample="$area/$codec.sample"
        ffmpeg -nostdin -v error -f lavfi -i sine=frequency=601:duration=0.5 -vn -c:a "$codec" -f "$format" "$sample"
    fi
    for impl in strict original; do
        cmd=(gst-launch-1.0 -q filesrc location="$sample" '!' "$demux" '!' "avdec_$codec" '!' filesink location="$area/$codec-$impl.pcm")
        if [[ $impl == strict ]]; then "${strict_env[@]}" "${cmd[@]}"; else "${original_env[@]}" "${cmd[@]}"; fi
    done
    test -s "$area/$codec-strict.pcm"
    cmp "$area/$codec-strict.pcm" "$area/$codec-original.pcm"
    printf '%s PCM identical, %s bytes\n' "$codec" "$(wc -c <"$area/$codec-strict.pcm")"
done
