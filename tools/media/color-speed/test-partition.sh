#!/usr/bin/env bash
# Test-only copy of upstream GStreamer 1.26.1, never installed or used by Wine.
set -euo pipefail
cd "$(dirname "$0")"
out=$(cd ../../.. && pwd)/build/color-speed
archive=${1:-$out/gst-plugins-base-1.26.1.tar.xz}
digest=659553636f84dcf388cad5cf6530e02b0b2d3dc450e76199287ba9db6a6c5226
[[ -f "$archive" && $(sha256sum <"$archive" | cut -d' ' -f1) == "$digest" ]] ||
    { echo 'Provide verified gst-plugins-base-1.26.1.tar.xz as the first argument' >&2; exit 2; }
mkdir -p "$out"
work=$(mktemp -d "$out/partition.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
subtree=gst-plugins-base-1.26.1/gst-libs/gst/video
tar -xf "$archive" -C "$work" "$subtree"
src=$work/$subtree
ln -s "$src/video-orc-dist.h" "$work/video-orc.h"
read -ra includes <<< "$(pkg-config --cflags gstreamer-video-1.0)"
read -ra libs <<< "$(pkg-config --libs gstreamer-video-1.0)"
common=(-O2 -std=gnu11 -DDISABLE_ORC -I"$work" -I"$src" "${includes[@]}")
objects=()
for part in video-chroma video-format video-orc-dist; do
    "${CC:-cc}" "${common[@]}" -c "$src/$part.c" -o "$work/$part.o"
    objects+=("$work/$part.o")
done
# Only for the progressive, two-row, offset -1 case. Align every cold cache
# miss to the same pair as a serial walk. No changes to interpolation or NEON.
python3 - "$src/video-converter.c" "$work/control.c" <<'PY'
from pathlib import Path
import sys
text = Path(sys.argv[1]).read_text()
anchor = "if (start_line < n_lines + convert->up_offset) {"
assert text.count(anchor) == 1
control = ("if ((n_lines == 2 && convert->up_offset == -1) ? !(start_line & 1) "
           ": (start_line < n_lines + convert->up_offset)) {")
Path(sys.argv[2]).write_text(text.replace(anchor, control))
PY
for mode in stock aligned; do
    source=$src/video-converter.c
    args=()
    if [[ $mode == aligned ]]; then
        source=$work/control.c
        args+=(--aligned-control)
    fi
    "${CC:-cc}" "${common[@]}" -c "$source" -o "$work/converter.o"
    "${CC:-cc}" -O2 -std=c11 -Wall -Wextra -Werror "${includes[@]}" test-partition.c \
        "$work/converter.o" "${objects[@]}" "${libs[@]}" -lm -o "$work/test"
    "$work/test" "${args[@]}"
done
echo 'Partition diagnosis reproduced. Stock multithread output is not byte equivalent.'
