#!/usr/bin/env bash
# Host metadata only. Optional arguments are 720p.fixture 720p.h264 uncropped.h264 1080p.fixture 1080p.h264.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/hwcodec-uncrop
out=$(mktemp "$PWD/build/hwcodec-uncrop/test-crop-XXXXXXXX")
trap 'rm -f "$out"' EXIT
flags=(-std=c11 -O2 -Wall -Wextra -Wconversion -Werror)
flags+=(-DTEST_GST_WRITER -Wl,--wrap=gst_h264_bit_writer_sps)
if [[ "${SANITIZE:-0}" == 1 ]]; then
    flags+=(-fno-omit-frame-pointer -fsanitize=address,undefined)
fi
pkg-config --atleast-version=1.22 gstreamer-codecparsers-1.0
read -r -a deps <<<"$(pkg-config --cflags --libs gstreamer-codecparsers-1.0)"
"${CC:-cc}" "${flags[@]}" -Itools/media tests/test-avc-crop.c tools/media/avc_crop.c \
    "${deps[@]}" -o "$out"
"$out" "$@"
