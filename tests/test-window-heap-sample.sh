#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
lab=$root/build/gst-stratos-heap
bash scripts/build-gst-stratos.sh --heap-sample
cp "$root/tools/media/gst-stratos-test.c" "$lab/src/tools/media/"
read -ra flags <<< "$(pkg-config --cflags --libs gstreamer-check-1.0 gstreamer-video-1.0)"
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -DSTRATOS_HEAP_SAMPLE -I"$lab/src/tools/media" \
    -I"$root/tools/media" "$root/tests/window-heap-sample.c" "${flags[@]}" -o "$lab/heap-test"
export GST_PLUGIN_SYSTEM_PATH_1_0='' GST_PLUGIN_PATH_1_0='' GST_REGISTRY_FORK=no
export GST_REGISTRY_1_0="$lab/test-registry.bin" GST_DEBUG_NO_COLOR=1 GST_DEBUG=stratoscodec:4
STRATOS_HEAP_SAMPLE=1 "$lab/heap-test" FlightSimulator2024.exe 2 2>"$lab/on.log"
STRATOS_HEAP_SAMPLE=1 "$lab/heap-test" steamwebhelper.exe 0 2>"$lab/wrong.log"
STRATOS_HEAP_SAMPLE=0 "$lab/heap-test" FlightSimulator2024.exe 0 2>"$lab/off.log"
python3 -B - "$lab" <<'PY'
import re, runpy, sys
from pathlib import Path
area = Path(sys.argv[1])
record = runpy.run_path("scripts/window_codec_evidence.py")["RECORD"]
for mode in ("on", "wrong", "off"):
    lines = (area / (mode + ".log")).read_text().splitlines()
    video = [line[line.index("hardware-output "):] for line in lines if "hardware-output " in line]
    assert video and all(record.fullmatch(msg) for msg in video)
    assert sum(line.endswith("hardware-eos component=mock total=1240") for line in lines) == 1
    heap = [line.split("heap-sample ", 1)[1] for line in lines if "heap-sample " in line]
    assert len(heap) == (2 if mode == "on" else 0), heap
    assert all(re.fullmatch(r"1 [0-9]+ [0-9]+ 23 101 102 103 104 105", sample) for sample in heap), heap
print("PASS sparse numeric heap sampling, opt-in/process gates, frame delivery, hardware evidence and EOS")
PY
ndk=${ANDROID_NDK_HOME:-$root/build/android-sdk/ndk/27.0.12077973}
readelf="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-readelf"
symbols=$("$readelf" --dyn-syms "$lab/profile/libgststratos.so")
grep -Eq '[[:space:]]mallinfo@LIBC' <<<"$symbols"
if grep -Eq '[[:space:]]mallopt(@|$)' <<<"$symbols"; then
    echo 'Unexpected allocator mutation import' >&2
    exit 1
fi
