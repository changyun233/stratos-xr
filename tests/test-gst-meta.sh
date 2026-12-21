#!/usr/bin/env bash
# Only synthetic raw planes and a mock decoder factory. No device or Wine.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/gst-stratos-meta
area=$(mktemp -d "$PWD/build/gst-stratos-meta/test.XXXXXXXX")
trap 'rm -rf "$area"' EXIT
mkdir "$area/plugins"
dir=$(pkg-config --variable=pluginsdir gstreamer-1.0)
for plugin in coreelements videoconvertscale videotestsrc; do
    ln -s "$dir/libgst$plugin.so" "$area/plugins/"
done
read -ra gst <<< "$(pkg-config --cflags --libs gstreamer-check-1.0 gstreamer-video-1.0)"
common=(-std=c11 -O2 -Wall -Wextra -Werror)
extra=()
if [[ ${SANITIZE:-0} == 1 ]]; then extra+=(-fsanitize=address,undefined -fno-omit-frame-pointer); fi
"${CC:-cc}" "${common[@]}" "${extra[@]}" tests/test-gst-meta.c "${gst[@]}" -o "$area/check"
export GST_PLUGIN_SYSTEM_PATH_1_0='' GST_PLUGIN_PATH_1_0="$area/plugins"
export GST_REGISTRY_1_0="$area/registry.bin" GST_REGISTRY_FORK=no
export GST_DEBUG_NO_COLOR=1 GST_DEBUG=stratoscodec:4 G_DEBUG=fatal-warnings
unset GST_DEBUG_FILE GST_TRACERS
if [[ ${1:-} == --leaks ]]; then
    test -f "$dir/libgstcoretracers.so"
    ln -s "$dir/libgstcoretracers.so" "$area/plugins/"
    export GST_TRACERS=leaks GST_DEBUG=stratoscodec:4,GST_TRACER:7
fi
check_log() {
    local report=$1
    shift
    "$@" 2>"$area/$report.log" || { tail -n 24 "$area/$report.log" >&2; exit 1; }
    if [[ ${GST_TRACERS:-} == leaks ]]; then
        grep -q 'new format string: object-alive,' "$area/$report.log"
        if grep -E 'object-alive, type-name=\(string\)[^%]|Leaks detected' "$area/$report.log"; then exit 1; fi
    fi
}
check_log lifecycle "$area/check"
check_log stress "$area/check" --stress
unset GST_TRACERS
export GST_DEBUG=stratoscodec:4 GST_REGISTRY_1_0="$area/dynamic.bin"
plugin=$area/plugins/libgststratos.so
"${CC:-cc}" "${common[@]}" -shared -fPIC -DSTRATOS_CONVERSION_META -DGST_STRATOS_FACTORY_TEST \
    tools/media/gst-stratos-test.c "${gst[@]}" -o "$plugin"
flow=(gst-launch-1.0 -q --gst-plugin-load="$plugin" videotestsrc num-buffers=10
      ! video/x-raw,format=NV12,width=3840,height=2160,colorimetry=bt709,chroma-site=mpeg2
      ! videoconvert name=PRIVATE_NAME n-threads=8 ! video/x-raw,format=BGRA ! fakesink)
check_log cold "${flow[@]}"
check_log cached "${flow[@]}"
GST_DEBUG=stratoscodec:3 check_log disabled "${flow[@]}"
python3 -B - "$area" <<'PY'
import re
import sys
from pathlib import Path

def records(name):
    lines = (Path(sys.argv[1]) / (name + ".log")).read_text().splitlines()
    selected = [line for line in lines if "converter-meta " in line]
    result = []
    for line in selected:
        assert "PRIVATE" not in line and "hardware-output" not in line
        assert "stratoscodec " in line and " INFO " in line
        msg = line.split("converter-meta ")[1]
        match = re.fullmatch(
            r"in=NV12 size_in=(32x24|3840x2160) site_in=([12]) color_in=2,3,5,1 "
            r"out=BGRA size_out=\1 site_out=0 color_out=1,1,5,1 "
            r"passthrough=0 config=([01]) threads=([38]) cpus=([0-9]{1,3})", msg)
        assert match, msg
        result.append(match.groups()[:4])
    return result

first = ("32x24", "2", "0", "8")
assert records("lifecycle") == [first, ("32x24", "1", "0", "8"), ("32x24", "2", "1", "3")]
assert len(records("stress")) >= 20
assert records("cold") == records("cached") == [("3840x2160", "2", "0", "8")]
assert not records("disabled")
print("PASS independent converter metadata, privacy, re-negotiation, teardown and cached registry")
PY
