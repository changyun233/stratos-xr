#!/usr/bin/env python3
"""Measure native MSFS 2024 windowed frame cadence from Present events.

Acceptance metadata identifies the scene, process, API, display mode, and source,
and declares the output and internal rendering sizes. The native trace verifies
the WSI surface and swap-chain buffer sizes independently. Use start_ns and
end_ns in the trace clock to mark a stable 120-second scene with a recorded frame
at or before the start and at or after the end.

Metadata keys are schema_version (1), scene (main-menu, free-flight-map, or
c172-runway), process (FlightSimulator2024.exe), source (vkd3d-present), api
(d3d12), mode (windowed-2d), output_size and render_size ([1920, 1080]),
frame_generation (false), start_ns and end_ns. For c172-runway, set aircraft
to Cessna 172. You can bind metadata to the input file with timestamp_file_sha256.
"""

import argparse
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import hashlib
from io import StringIO
import json
from pathlib import Path
import re
import sys


NANOSECONDS = 1_000_000_000
TARGET_FPS = 36
MIN_DURATION_NS = 120 * NANOSECONDS
MAX_U64 = (1 << 64) - 1
UINT = re.compile(r"[0-9]{1,20}")
SEQUENCE_HEADER = "timestamp_ns,sequence"
VKD3D_HEADER = "present_count,timestamp_ns,width,height,buffer_width,buffer_height"
TARGET_SIZE = (1920, 1080)
SCENES = ("main-menu", "free-flight-map", "c172-runway")


@dataclass(frozen=True)
class Present:
    timestamp_ns: int
    sequence: int | None = None
    surface_size: tuple[int, int] | None = None
    buffer_size: tuple[int, int] | None = None


def parse_uint(value, label):
    if not UINT.fullmatch(value):
        raise ValueError(f"{label}: expected an unsigned 64-bit decimal integer")
    number = int(value)
    if number > MAX_U64:
        raise ValueError(f"{label}: expected an unsigned 64-bit decimal integer")
    return number


def read_presents(lines):
    """Read plain nanoseconds, sequenced nanoseconds, or the native vkd3d CSV."""
    presents = []
    header = "timestamp_ns"
    for line_number, raw in enumerate(lines, 1):
        line = raw.rstrip("\r\n")
        if line_number == 1 and line in (SEQUENCE_HEADER, VKD3D_HEADER):
            header = line
            continue
        location = f"line {line_number}"
        if header == VKD3D_HEADER and not raw.endswith("\n"):
            raise ValueError(f"{location}: incomplete native CSV row")
        fields = line.split(",")
        columns = header.split(",")
        if len(fields) != len(columns):
            raise ValueError(f"{location}: expected {header}")
        values = [parse_uint(field, f"{location} {column}") for field, column in zip(fields, columns)]
        if header == VKD3D_HEADER:
            sequence, timestamp, width, height, buffer_width, buffer_height = values
            present = Present(timestamp, sequence, (width, height), (buffer_width, buffer_height))
        else:
            present = Present(*values)
        if presents and present.timestamp_ns <= presents[-1].timestamp_ns:
            raise ValueError(f"{location}: timestamp_ns must strictly increase")
        if presents and present.sequence is not None:
            expected = presents[-1].sequence + 1
            if present.sequence < expected or (header == SEQUENCE_HEADER and present.sequence != expected):
                raise ValueError(f"{location}: expected sequence {expected}, got {present.sequence}")
        presents.append(present)
    if len(presents) < 2:
        raise ValueError("at least two Present timestamps are required")
    return presents, header


def ceiling_fraction(count, numerator, denominator):
    return (count * numerator + denominator - 1) // denominator


def measure(timestamps):
    intervals = sorted(end - start for start, end in zip(timestamps, timestamps[1:]))
    count = len(intervals)
    duration_ns = timestamps[-1] - timestamps[0]
    p75_ns = intervals[ceiling_fraction(count, 75, 100) - 1]
    p99_ns = intervals[ceiling_fraction(count, 99, 100) - 1]
    slowest_1_count = ceiling_fraction(count, 1, 100)
    slowest_25_count = ceiling_fraction(count, 25, 100)
    slowest_25_ns = sum(intervals[-slowest_25_count:])
    on_target = sum(interval * TARGET_FPS <= NANOSECONDS for interval in intervals)
    return {
        "present_count": len(timestamps),
        "interval_count": count,
        "duration_ns": duration_ns,
        "average_fps": count * NANOSECONDS / duration_ns,
        "p75_frame_time_ns": p75_ns,
        "p75_fps": NANOSECONDS / p75_ns,
        "p99_frame_time_ns": p99_ns,
        "p99_fps": NANOSECONDS / p99_ns,
        "one_percent_low_fps": slowest_1_count * NANOSECONDS / sum(intervals[-slowest_1_count:]),
        "slowest_25_percent_interval_count": slowest_25_count,
        "slowest_25_percent_total_ns": slowest_25_ns,
        "slowest_25_percent_fps": slowest_25_count * NANOSECONDS / slowest_25_ns,
        "max_frame_time_ns": intervals[-1],
        "intervals_at_target": on_target,
        "intervals_over_target_budget": count - on_target,
        "p75_meets_target": p75_ns * TARGET_FPS <= NANOSECONDS,
        "slowest_25_percent_meets_target": slowest_25_ns * TARGET_FPS <= slowest_25_count * NANOSECONDS,
    }


def read_metadata(path):
    def unique_object(pairs):
        data = {}
        for key, value in pairs:
            if key in data:
                raise ValueError(f"duplicate metadata field {key!r}")
            data[key] = value
        return data

    with path.open(encoding="utf-8") as source:
        metadata = json.load(source, object_pairs_hook=unique_object)
    if not isinstance(metadata, dict) or type(metadata.get("schema_version")) is not int or metadata["schema_version"] != 1:
        raise ValueError("metadata must be a JSON object with schema_version 1")
    return metadata


def select_window(presents, metadata):
    start, end = metadata.get("start_ns"), metadata.get("end_ns")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= MAX_U64:
        raise ValueError("metadata start_ns and end_ns must define an increasing nanosecond window")
    timestamps = [present.timestamp_ns for present in presents]
    first = bisect_right(timestamps, start) - 1
    last = bisect_left(timestamps, end)
    if first < 0 or last == len(timestamps):
        raise ValueError("Present data must cover both scene boundaries in the same timestamp clock")
    # An interval intersecting a boundary may contain a stall. Keep its full duration.
    return presents[first:last + 1], end - start


def capture_issues(metadata, header, scene, surface_sizes, buffer_sizes):
    if metadata is None:
        return ["capture metadata is required for acceptance"]

    expected_fields = {
        "process": "FlightSimulator2024.exe",
        "source": "vkd3d-present",
        "api": "d3d12",
        "mode": "windowed-2d",
        "output_size": list(TARGET_SIZE),
        "render_size": list(TARGET_SIZE),
    }
    if metadata.get("scene") == "c172-runway":
        expected_fields["aircraft"] = "Cessna 172"
    issues = [f"metadata {key} must be {expected!r}" for key, expected in expected_fields.items()
              if metadata.get(key) != expected]
    if metadata.get("frame_generation") is not False:
        issues.append("metadata frame_generation must be false")
    if metadata.get("scene") not in SCENES:
        issues.append(f"metadata scene must be one of {', '.join(SCENES)}")
    if scene is not None and scene != metadata.get("scene"):
        issues.append(f"metadata scene must be {scene!r} for this capture")
    if header != VKD3D_HEADER:
        issues.append("native vkd3d CSV is required to verify the measured output size and sequence")
    elif surface_sizes != [TARGET_SIZE] or buffer_sizes != [TARGET_SIZE]:
        issues.append("all measured WSI surfaces and swap-chain buffers must be 1920x1080")
    return issues


def analyze(path, metadata_path=None, scene=None):
    data = path.read_bytes()
    presents, header = read_presents(StringIO(data.decode("ascii")))
    digest = hashlib.sha256(data).hexdigest()
    metadata = read_metadata(metadata_path) if metadata_path is not None else None
    requested_duration_ns = None
    if metadata is not None:
        presents, requested_duration_ns = select_window(presents, metadata)

    timestamps = [present.timestamp_ns for present in presents]
    metrics = measure(timestamps)
    surface_sizes = sorted({present.surface_size for present in presents if present.surface_size is not None})
    buffer_sizes = sorted({present.buffer_size for present in presents if present.buffer_size is not None})
    issues = capture_issues(metadata, header, scene, surface_sizes, buffer_sizes)
    if metadata is not None and metadata.get("timestamp_file_sha256", digest) != digest:
        issues.append("timestamp file SHA-256 does not match the metadata")
    duration_ns = metrics["duration_ns"] if requested_duration_ns is None else requested_duration_ns
    if duration_ns < MIN_DURATION_NS:
        issues.append(f"at least {MIN_DURATION_NS // NANOSECONDS} seconds of scene coverage are required")
    verdict = "unverified"
    if not issues:
        verdict = "pass" if metrics["slowest_25_percent_meets_target"] else "fail"
    sequence = presents[0].sequence
    absent_sequences = None if sequence is None else presents[-1].sequence - sequence - len(presents) + 1
    return {
        "verdict": verdict,
        "acceptance_issues": issues,
        "target_slowest_25_percent_fps": TARGET_FPS,
        "timestamp_file": str(path),
        "timestamp_file_sha256": digest,
        "input_columns": header.split(","),
        "scene_duration_ns": requested_duration_ns,
        "first_present_ns": timestamps[0],
        "last_present_ns": timestamps[-1],
        "absent_sequences": absent_sequences,
        "wsi_surface_sizes": surface_sizes,
        "swapchain_buffer_sizes": buffer_sizes,
        "metadata": metadata,
        "metrics": metrics,
    }


def suite(captures):
    results = {scene: analyze(*paths, scene=scene) for scene, paths in captures.items()}
    issues = []
    scene_results = list(results.items())
    for index, (scene, current) in enumerate(scene_results):
        for other_scene, other in scene_results[:index]:
            start = max(current["metadata"]["start_ns"], other["metadata"]["start_ns"])
            end = min(current["metadata"]["end_ns"], other["metadata"]["end_ns"])
            same_span = (current["first_present_ns"], current["last_present_ns"], current["metrics"]) == (
                other["first_present_ns"], other["last_present_ns"], other["metrics"])
            if start < end and (current["timestamp_file_sha256"] == other["timestamp_file_sha256"] or same_span):
                issues.append(f"{other_scene} and {scene} overlap on the same Present data")

    verdicts = {result["verdict"] for result in results.values()}
    verdict = "pass"
    if issues or "unverified" in verdicts:
        verdict = "unverified"
    elif "fail" in verdicts:
        verdict = "fail"
    return {"verdict": verdict, "acceptance_issues": issues, "scenes": results}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Exit 0 for a pass or statistics without metadata, 1 for a missed target, 2 for invalid or unverified evidence.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    single = commands.add_parser("measure", help="Report one capture")
    single.add_argument("timestamps", type=Path)
    single.add_argument("--metadata", type=Path, help="JSON scene bounds and settings in the Present clock")
    group = commands.add_parser("suite", help="Require a pass in each scene")
    for scene in SCENES:
        group.add_argument(f"--{scene}", nargs=2, metavar=("TIMESTAMPS", "METADATA"), type=Path,
                           required=scene != "c172-runway")
    args = parser.parse_args(argv)
    try:
        if args.command == "measure":
            report = analyze(args.timestamps, args.metadata)
        else:
            captures = {scene: getattr(args, scene.replace("-", "_")) for scene in SCENES
                        if getattr(args, scene.replace("-", "_")) is not None}
            report = suite(captures)
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, ValueError) as error:
        print(f"window_fps: {error}", file=sys.stderr)
        return 2
    if args.command == "measure" and args.metadata is None:
        return 0
    return {"pass": 0, "fail": 1, "unverified": 2}[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
