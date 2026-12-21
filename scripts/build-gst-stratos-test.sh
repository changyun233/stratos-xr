#!/usr/bin/env bash
# Exercise the GStreamer base class, plugin loader and hardware-failure behavior on the host.
set -euo pipefail
cd "$(dirname "$0")/.."
out=$PWD/build/gst-stratos
mkdir -p "$out"
area=$(mktemp -d "$out/test.XXXXXX")
trap 'rm -rf "$area"' EXIT
mkdir "$area/plugins"
read -ra flags <<< "$(pkg-config --cflags --libs gstreamer-check-1.0 gstreamer-video-1.0)"
cc -std=c11 -O2 -Wall -Wextra -Werror tools/media/gst-stratos-test.c "${flags[@]}" -o "$area/check"
cc -std=c11 -O2 -fPIC -shared -Wall -Wextra -Werror -DGST_STRATOS_FACTORY_TEST \
    tools/media/gst-stratos-test.c "${flags[@]}" -o "$area/plugins/libgststratos.so"
export GST_PLUGIN_SYSTEM_PATH_1_0='' GST_PLUGIN_PATH_1_0="$area/plugins"
export GST_REGISTRY_1_0="$area/registry.bin"
"$area/check"
gst-inspect-1.0 stratosh264dec > "$area/features"
rg -q 'Codec/Decoder/Video/Hardware' "$area/features"
if gst-inspect-1.0 avdec_h264 >/dev/null 2>&1 || gst-inspect-1.0 openh264dec >/dev/null 2>&1; then
    echo "Unexpected software AVC factory in private test profile" >&2; exit 1
fi
if [[ ${1:-} == --parser ]]; then
    fixture="$PWD/build/hwcodec-test/720p.h264"
    [[ -s "$fixture" ]] || { echo "Missing the generated 720p AVC test fixture" >&2; exit 1; }
    dir=$(pkg-config --variable=pluginsdir gstreamer-1.0)
    for plugin in coreelements videoparsersbad debug deinterlace videofilter; do ln -s "$dir/libgst$plugin.so" "$area/plugins/"; done
    for element in capssetter deinterlace videoflip; do gst-inspect-1.0 "$element" > /dev/null; done
    GST_DEBUG_NO_COLOR=1 GST_DEBUG=stratoscodec:4 gst-launch-1.0 -q filesrc location="$fixture" \
        ! h264parse ! stratosh264dec ! fakesink 2>"$area/parser.log"
    rg -q 'hardware-eos component=mock total=72$' "$area/parser.log"
fi
dir=$(pkg-config --variable=pluginsdir gstreamer-1.0)
cc -std=c11 -O2 -Wall -Wextra -Werror tools/media/gst-stratos-ranks.c "${flags[@]}" -o "$area/ranks"
ln -s "$dir/libgstlibav.so" "$area/plugins/"
ranks=$("$area/ranks" emit)
GST_PLUGIN_FEATURE_RANK="$ranks" "$area/ranks" check
if [[ ${1:-} == --parser ]]; then
    for plugin in asf playback typefindfunctions; do ln -s "$dir/libgst$plugin.so" "$area/plugins/"; done
    ffmpeg -nostdin -v error -f lavfi -i sine=frequency=440:duration=0.25 -vn -c:a wmav2 "$area/sine.wma"
    GST_PLUGIN_FEATURE_RANK="$ranks" gst-launch-1.0 -q filesrc location="$area/sine.wma" \
        ! asfdemux ! decodebin ! audio/x-raw ! filesink location="$area/pcm.raw"
    [[ -s "$area/pcm.raw" ]]
fi
echo "Hardware adapter and private registry tests passed"
