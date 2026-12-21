#!/usr/bin/env bash
# Host raw-format probes only. Do not load the system plugin registry.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/gst-stratos-review
area=$(mktemp -d "$PWD/build/gst-stratos-review/test.XXXXXXXX")
trap 'rm -rf "$area"' EXIT
mkdir "$area/plugins"
read -ra flags <<< "$(pkg-config --cflags --libs gstreamer-check-1.0 gstreamer-video-1.0)"
common=(-std=c11 -O2 -Wall -Wextra -Werror)
if [[ ${SANITIZE:-0} == 1 ]]; then common+=(-fsanitize=address,undefined -fno-omit-frame-pointer); fi
for mode in off on; do
    if [[ "$mode" == on ]]; then common+=(-DSTRATOS_REVIEW_CONVERSION); fi
    "${CC:-cc}" "${common[@]}" tests/test-gst-conversion.c "${flags[@]}" -o "$area/$mode"
done
dir=$(pkg-config --variable=pluginsdir gstreamer-1.0)
for plugin in coreelements videoconvertscale videofilter debug deinterlace; do
    ln -s "$dir/libgst$plugin.so" "$area/plugins/"
done
export GST_PLUGIN_SYSTEM_PATH_1_0='' GST_PLUGIN_PATH_1_0="$area/plugins"
export GST_REGISTRY_1_0="$area/registry.bin" GST_REGISTRY_FORK=no
export GST_DEBUG_NO_COLOR=1 GST_DEBUG=stratoscodec:4 G_DEBUG=fatal-warnings
if [[ ${1:-} == --leaks ]]; then
    # Host-only GStreamer object accounting during gst_deinit().
    test -f "$dir/libgstcoretracers.so"
    ln -s "$dir/libgstcoretracers.so" "$area/plugins/"
    export GST_TRACERS=leaks GST_DEBUG=stratoscodec:4,GST_TRACER:7
fi
run_case() {
    "$area/$1" "$2" 2>"$area/$3.log" || { cat "$area/$3.log" >&2; exit 1; }
    if [[ ${GST_TRACERS:-} == leaks ]]; then
        grep -q 'new format string: object-alive,' "$area/$3.log"
        if grep -E 'object-alive, type-name=\(string\)[^%]|Leaks detected' "$area/$3.log"; then exit 1; fi
    fi
}
run_case on replay replay
for fmt in NV12 I420 BGRA queue; do run_case on "$fmt" "$fmt"; done
run_case off I420 off
python3 -B - "$area" <<'PY'
from pathlib import Path
import re, runpy, sys
area = Path(sys.argv[1])
record = runpy.run_path("scripts/window_codec_evidence.py")["RECORD"]
assert (area / "replay.log").read_text().count("hardware-eos component=mock total=7005") == 2
for name in ("NV12", "I420", "BGRA", "queue", "off"):
    rows = (area / (name + ".log")).read_text().splitlines()
    assert not any("WARN" in row or "ERROR" in row for row in rows)
    assert sum("hardware-eos component=mock total=72" in row for row in rows) == 1
    hw = [re.split("gststratos[.]c:[0-9]+:publish:<[A-Za-z0-9_-]+> ", row)[1]
          for row in rows if "hardware-output " in row]
    assert hw and all(record.fullmatch(msg) for msg in hw)
    raw = [row.split("raw-conversion ")[1] for row in rows if "raw-conversion " in row]
    if name == "off":
        assert not raw
    elif name == "queue":
        assert raw and set(raw) == {"stage=unobserved"}
    else:
        first = "stage=first in=NV12 size_in=3x3 color_in=unset out=NV12 size_out=3x3 color_out=unset passthrough=1"
        second = f"stage=second in=NV12 size_in=3x3 color_in=unset out={name} size_out=3x3 color_out="
        assert raw and len(raw) % 2 == 0
        for row in raw[::2]:
            assert row == first, row
        for row in raw[1::2]:
            assert re.fullmatch(second + "(?:unset|sRGB|other|absent) passthrough=" + str(int(name == "NV12")), row), row
print("PASS conversion trace, privacy, disabled mode, evidence format, EOS and flush replay")
PY
