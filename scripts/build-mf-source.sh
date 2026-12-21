#!/usr/bin/env bash
# No game assets. The executable opens sample.mp4 in its working directory.
set -euo pipefail
cd "$(dirname "$0")/.."
out=build/mf/hw-source
mkdir -p "$out"
build/fibers/toolchain/bin/x86_64-w64-mingw32-clang -std=c11 -O2 -Wall -Wextra -Werror \
    -Wl,--no-insert-timestamp tools/media/mf-source.c -o "$out/MFSource.exe" \
    -lmfreadwrite -lmfplat -lmfuuid -lole32 -luuid
ffmpeg -nostdin -hide_banner -loglevel error -y -f lavfi -i testsrc2=size=1920x1080:rate=30 \
    -an -frames:v 60 -c:v libx264 -threads 2 -preset veryfast -pix_fmt yuv420p -crf 20 \
    -bf 2 -g 30 -color_primaries bt709 -colorspace bt709 -color_trc bt709 -color_range tv \
    -movflags +faststart "$out/sample.mp4"
