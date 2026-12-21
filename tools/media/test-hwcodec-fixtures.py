#!/usr/bin/env python3
"""Generate synthetic Annex B access units and Linux reference plane CRCs."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from zlib import crc32


FRAME_COUNT = 72
GOP = 24
TIMEBASE = 90_000
SAMPLES = (
    ("720p", 1280, 720, (32, 32, 8, 8), "tv", "yuv420p", 2),
    ("1080p", 1920, 1080, (0, 0, 0, 8), "pc", "yuvj420p", 1),
)
START_CODE = re.compile(rb"\x00\x00(?:\x00)?\x01(.)", re.DOTALL)


def ffmpeg(*args, **kwargs):
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *args], check=True, **kwargs)


def probe(path, select, entries, kind):
    raw = subprocess.check_output(["ffprobe", "-v", "error", "-flags", "+unaligned", "-select_streams", "v:0", select,
                                   "-show_entries", entries, "-of", "json", path])
    return json.loads(raw)[kind]


def pts_us(value):
    return round(Fraction(int(value) * 1_000_000, TIMEBASE))


def exact_frame(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Linux reference decoded fewer frames than the sample contains")
    return data


def generate(directory, output, sample):
    name, width, height, crop, color_range, reference_format, android_range = sample
    left, right, top, bottom = crop
    coded_width, coded_height = width + left + right, height + top + bottom
    source = directory / f"{name}.mp4"
    annex_b = directory / f"{name}.h264"
    source_filter = f"testsrc2=size={coded_width}x{coded_height}:rate=30"
    ffmpeg("-f", "lavfi", "-i", source_filter, "-an", "-frames:v", str(FRAME_COUNT),
           "-vf", f"scale=in_range=tv:out_range={color_range},format=yuv420p", "-filter_threads", "1",
           "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "20", "-profile:v", "high",
           "-g", str(GOP), "-bf", "2", "-x264-params", "b-adapt=0:b-pyramid=none:open-gop=0:scenecut=0:repeat-headers=1:aud=1",
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", color_range,
           "-video_track_timescale", str(TIMEBASE), source)
    offsets = ":".join(f"crop_{side}={value}" for side, value in zip(("left", "right", "top", "bottom"), crop))
    ffmpeg("-i", source, "-map", "0:v:0", "-c:v", "copy", "-bsf:v", f"h264_mp4toannexb,h264_metadata={offsets}",
           "-f", "h264", annex_b)

    timing = probe(source, "-show_packets", "packet=pts,dts,flags", "packets")
    stream = probe(source, "-show_streams", "stream=time_base", "streams")
    layout = probe(annex_b, "-show_packets", "packet=pos,size,flags", "packets")
    frames = probe(annex_b, "-show_frames", "frame=pict_type,width,height,pix_fmt,color_space,color_range", "frames")
    if (len(timing), len(layout), len(frames)) != (FRAME_COUNT,) * 3 or len(stream) != 1 or stream[0]["time_base"] != "1/90000":
        raise ValueError(f"{name}: unexpected packet count or reference timebase")
    if not any(frame["pict_type"] == "B" for frame in frames):
        raise ValueError(f"{name}: sample must contain B frames")
    for frame in frames:
        if (frame["width"], frame["height"], frame["pix_fmt"], frame["color_space"], frame["color_range"]) != (
                width, height, reference_format, "bt709", color_range):
            raise ValueError(f"{name}: Linux decoder returned unexpected visible geometry or color")

    payload = annex_b.read_bytes()
    access_units = []
    keyframes = []
    next_offset = 0
    for index, (stamp, packet) in enumerate(zip(timing, layout)):
        offset, size = int(packet["pos"]), int(packet["size"])
        key = "K" in stamp["flags"]
        if offset != next_offset or size <= 0 or key != ("K" in packet["flags"]):
            raise ValueError(f"{name}: Annex B packet layout does not match timestamped source")
        next_offset += size
        if key:
            keyframes.append(index)
            types = {match[1][0] & 31 for match in START_CODE.finditer(payload[offset:next_offset])}
            if not {5, 7, 8} <= types:
                raise ValueError(f"{name}: keyframe is missing an IDR, SPS or PPS")
        access_units.append((offset, size, pts_us(stamp["pts"]), pts_us(stamp["dts"]), int(key)))
    decode_pts = [packet[2] for packet in access_units]
    dts = [packet[3] for packet in access_units]
    if (next_offset != len(payload) or keyframes != [0, GOP, 2 * GOP] or len(set(decode_pts)) != FRAME_COUNT
            or dts != sorted(set(dts)) or decode_pts == sorted(decode_pts)
            or min(decode_pts[GOP:]) != access_units[GOP][2] or max(decode_pts[:GOP]) >= min(decode_pts[GOP:])):
        raise ValueError(f"{name}: sample does not support a deterministic closed-GOP seek")

    reference = directory / f"{name}.raw"
    ffmpeg("-threads", "1", "-flags", "+unaligned", "-i", annex_b, "-map", "0:v:0", "-c:v", "rawvideo", "-threads", "1",
           "-pix_fmt", reference_format, "-f", "rawvideo", reference)
    lines = ["STRATOS-H264-1", f"{width} {height} {FRAME_COUNT} {GOP} 1 {android_range} 3"]
    lines.extend(" ".join(map(str, packet)) for packet in access_units)
    plane_size = width * height
    with reference.open("rb") as stream:
        for pts in sorted(decode_pts):
            checksums = [crc32(exact_frame(stream, size)) for size in (plane_size, plane_size // 4, plane_size // 4)]
            lines.append(f"{pts} " + " ".join(f"{value:08x}" for value in checksums))
        if stream.read(1):
            raise ValueError(f"{name}: Linux decoder returned extra frames")
    manifest = directory / f"{name}.fixture"
    manifest.write_text("\n".join(lines) + "\n", encoding="ascii")
    annex_b.replace(output / annex_b.name)
    manifest.replace(output / manifest.name)
    print(f"{name} packets={len(access_units)} b_frames={sum(f['pict_type'] == 'B' for f in frames)} seek_packet={GOP}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="fixtures-", dir=output) as temporary:
        for sample in SAMPLES:
            generate(Path(temporary), output, sample)


if __name__ == "__main__":
    main()
