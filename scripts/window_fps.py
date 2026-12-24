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
render_size_source (UserCfg TAA fixed at 100% of native output), frame_generation
(false), pid, graphics_sha256, timestamp_file_sha256, start_ns, end_ns and
hardware_video with verified start and end evidence for the same Android PID.
For c172-runway, set aircraft to Cessna 172.

Run a suite in one PICO boot so all native vkd3d timestamps share the Wine QPC
clock. Scene intervals and the measured intervals they select must be disjoint.
Use --expected-graphics-sha256 to compare to an independently recorded baseline.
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

if __package__:
    from .window_codec_evidence import hardware_video_issues
else:
    from window_codec_evidence import hardware_video_issues


NANOSECONDS = 1_000_000_000
TARGET_FPS = 36
MIN_DURATION_NS = 120 * NANOSECONDS
MAX_U64 = (1 << 64) - 1
UINT = re.compile(r"[0-9]{1,20}")
SHA256 = re.compile(r"[0-9a-f]{64}")
SEQUENCE_HEADER = "timestamp_ns,sequence"
VKD3D_HEADER = "present_count,timestamp_ns,width,height,buffer_width,buffer_height"
VKD3D_CLOCK = "wine-qpc-ns"
TARGET_SIZE = (1920, 1080)
SCENES = ("main-menu", "free-flight-map", "c172-runway")
REQUIRED_SCENES = SCENES[:2]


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


def is_sha256(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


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
        "render_size_source": "UserCfg TAA fixed at 100% of native output",
    }
    if metadata.get("scene") == "c172-runway":
        expected_fields["aircraft"] = "Cessna 172"
    issues = [f"metadata {key} must be {expected!r}" for key, expected in expected_fields.items()
              if metadata.get(key) != expected]
    for field in ("output_size", "render_size"):
        size = metadata.get(field)
        if size == list(TARGET_SIZE) and any(type(dimension) is not int for dimension in size):
            issues.append(f"metadata {field} must contain integer dimensions")
    if metadata.get("frame_generation") is not False:
        issues.append("metadata frame_generation must be false")
    if type(metadata.get("pid")) is not int or not 0 < metadata["pid"] <= MAX_U64:
        issues.append("metadata pid must be a positive Android process ID")
    issues.extend(hardware_video_issues(metadata.get("hardware_video"), expected_pid=metadata.get("pid")))
    for field in ("graphics_sha256", "timestamp_file_sha256"):
        if not is_sha256(metadata.get(field)):
            issues.append(f"metadata {field} must be a lowercase SHA-256 digest")
    if metadata.get("timestamp_clock", VKD3D_CLOCK) != VKD3D_CLOCK:
        issues.append(f"metadata timestamp_clock must be {VKD3D_CLOCK!r} for native vkd3d Present timing")
    if metadata.get("scene") not in SCENES:
        issues.append(f"metadata scene must be one of {', '.join(SCENES)}")
    if scene is not None and scene != metadata.get("scene"):
        issues.append(f"metadata scene must be {scene!r} for this capture")
    if header != VKD3D_HEADER:
        issues.append("native vkd3d CSV is required to verify the measured output size and sequence")
    elif surface_sizes != [TARGET_SIZE] or buffer_sizes != [TARGET_SIZE]:
        issues.append("all measured WSI surfaces and swap-chain buffers must be 1920x1080")
    return issues


def read_active_idle_runs(idle_path, max_idle_age_ms, max_gap_ns=1_500_000_000):
    """Return contiguous (start_ns, end_ns) runs where focus holds and idle age <= limit."""
    import csv as _csv
    if type(max_idle_age_ms) is not int or max_idle_age_ms < 0:
        raise ValueError("max_idle_age_ms must be a non-negative integer")
    obs = []
    with idle_path.open(encoding="utf-8", newline="") as f:
        for row in _csv.DictReader(f):
            age_s = (row.get("last_input_age_ms") or "").strip()
            if not age_s:
                obs.append((parse_uint(row["timestamp_ns"], "idle timestamp_ns"), False))
                continue
            ts = parse_uint(row["timestamp_ns"], "idle timestamp_ns")
            ok = (row.get("foreground") == "1" and row.get("thread_focus") == "1"
                  and row.get("minimized") == "0" and int(age_s) <= max_idle_age_ms)
            obs.append((ts, ok))
    obs.sort(key=lambda item: item[0])
    runs = []
    cur_start = cur_end = None
    for ts, ok in obs:
        if not ok:
            if cur_start is not None and cur_end > cur_start:
                runs.append((cur_start, cur_end))
            cur_start = cur_end = None
            continue
        if cur_start is None:
            cur_start = cur_end = ts
        elif ts - cur_end <= max_gap_ns:
            cur_end = ts
        else:
            if cur_end > cur_start:
                runs.append((cur_start, cur_end))
            cur_start = cur_end = ts
    if cur_start is not None and cur_end > cur_start:
        runs.append((cur_start, cur_end))
    return runs


def measure_active_only(timestamps, idle_path, max_idle_age_ms):
    """Measure only intervals wholly contained in valid active (<60s idle) runs."""
    runs = read_active_idle_runs(idle_path, max_idle_age_ms)
    active_intervals = []
    dropped = 0
    for t0, t1 in zip(timestamps, timestamps[1:]):
        if any(lo <= t0 and t1 <= hi for lo, hi in runs):
            active_intervals.append(t1 - t0)
        else:
            dropped += 1
    if not active_intervals:
        raise ValueError(f"no Present intervals wholly within last_input_age_ms <= {max_idle_age_ms}")
    s = sorted(active_intervals)
    count = len(s)
    total_ns = sum(s)
    p50_ns = s[ceiling_fraction(count, 50, 100) - 1]
    p75_ns = s[ceiling_fraction(count, 75, 100) - 1]
    p95_ns = s[ceiling_fraction(count, 95, 100) - 1]
    slowest_25_count = ceiling_fraction(count, 25, 100)
    slowest_25_ns = sum(s[-slowest_25_count:])
    return {
        "max_idle_age_ms": max_idle_age_ms,
        "idle_csv": str(idle_path),
        "interval_count": count,
        "dropped_intervals": dropped,
        "duration_ns": total_ns,
        "average_fps": count * NANOSECONDS / total_ns,
        "p50_frame_time_ns": p50_ns,
        "p75_frame_time_ns": p75_ns,
        "p95_frame_time_ns": p95_ns,
        "slowest_25_percent_fps": slowest_25_count * NANOSECONDS / slowest_25_ns,
        "max_frame_time_ns": s[-1],
        "slowest_25_percent_meets_target": slowest_25_ns * TARGET_FPS <= slowest_25_count * NANOSECONDS,
    }


def analyze(path, metadata_path=None, scene=None, *, expected_graphics_sha256=None,
            max_idle_age_ms=None, idle_csv=None):
    if expected_graphics_sha256 is not None and not is_sha256(expected_graphics_sha256):
        raise ValueError("expected graphics SHA-256 must be a lowercase digest")
    if (max_idle_age_ms is None) != (idle_csv is None):
        raise ValueError("--max-idle-age-ms and --idle-csv must be supplied together")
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
    if metadata is not None:
        recorded_digest = metadata.get("timestamp_file_sha256")
        if is_sha256(recorded_digest) and recorded_digest != digest:
            issues.append("timestamp file SHA-256 does not match the metadata")
        if expected_graphics_sha256 is not None and metadata.get("graphics_sha256") != expected_graphics_sha256:
            issues.append("graphics SHA-256 does not match the expected baseline")
        if requested_duration_ns != MIN_DURATION_NS:
            issues.append(f"exactly {MIN_DURATION_NS // NANOSECONDS} seconds of scene coverage are required")
    verdict = "unverified"
    if not issues:
        verdict = "pass" if metrics["slowest_25_percent_meets_target"] else "fail"
    sequence = presents[0].sequence
    absent_sequences = None if sequence is None else presents[-1].sequence - sequence - len(presents) + 1
    result = {
        "verdict": verdict,
        "acceptance_issues": issues,
        "target_slowest_25_percent_fps": TARGET_FPS,
        "timestamp_file": str(path),
        "timestamp_file_sha256": digest,
        "timestamp_clock": VKD3D_CLOCK if header == VKD3D_HEADER else None,
        "input_columns": header.split(","),
        "expected_graphics_sha256": expected_graphics_sha256,
        "scene_duration_ns": requested_duration_ns,
        "first_present_ns": timestamps[0],
        "last_present_ns": timestamps[-1],
        "absent_sequences": absent_sequences,
        "wsi_surface_sizes": surface_sizes,
        "swapchain_buffer_sizes": buffer_sizes,
        "metadata": metadata,
        "metrics": metrics,
    }
    if max_idle_age_ms is not None and idle_csv is not None:
        result["active_only"] = measure_active_only(timestamps, Path(idle_csv), max_idle_age_ms)
    return result


def suite(captures, *, expected_graphics_sha256=None):
    results = {scene: analyze(*paths, scene=scene, expected_graphics_sha256=expected_graphics_sha256)
               for scene, paths in captures.items()}
    issues = [f"suite requires the {scene} scene" for scene in REQUIRED_SCENES if scene not in results]
    graphics = [result["metadata"].get("graphics_sha256") for result in results.values() if result["metadata"] is not None]
    digests = {digest for digest in graphics if is_sha256(digest)}
    shared_graphics = None
    if len(digests) > 1:
        issues.append("desktop graphics SHA-256 differs across scenes")
    elif len(digests) == 1 and len(graphics) == len(results) and all(is_sha256(item) for item in graphics):
        shared_graphics = next(iter(digests))
    scene_results = list(results.items())
    for index, (scene, current) in enumerate(scene_results):
        for other_scene, other in scene_results[:index]:
            first = max(current["first_present_ns"], other["first_present_ns"])
            last = min(current["last_present_ns"], other["last_present_ns"])
            if first < last:
                issues.append(f"{other_scene} and {scene} overlap in measured Present intervals in the same clock")

    verdicts = {result["verdict"] for result in results.values()}
    verdict = "pass"
    if issues or "unverified" in verdicts:
        verdict = "unverified"
    elif "fail" in verdicts:
        verdict = "fail"
    return {"verdict": verdict, "acceptance_issues": issues, "timestamp_clock": VKD3D_CLOCK,
            "clock_scope": "one PICO device boot", "graphics_sha256": shared_graphics,
            "expected_graphics_sha256": expected_graphics_sha256, "scenes": results}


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
    single.add_argument("--max-idle-age-ms", type=int,
                        help="Opt-in active-only split (e.g. 59000) requiring --idle-csv")
    single.add_argument("--idle-csv", type=Path,
                        help="Paired hw*-idle.csv for --max-idle-age-ms active-only evaluation")
    group = commands.add_parser("suite", help="Require a pass in each scene")
    for command in (single, group):
        command.add_argument("--expected-graphics-sha256", help="Desktop graphics SHA-256 recorded before the benchmark")
    for scene in SCENES:
        group.add_argument(f"--{scene}", nargs=2, metavar=("TIMESTAMPS", "METADATA"), type=Path,
                           required=scene in REQUIRED_SCENES)
    args = parser.parse_args(argv)
    try:
        if args.command == "measure":
            if args.expected_graphics_sha256 is not None and args.metadata is None:
                parser.error("--expected-graphics-sha256 requires --metadata")
            report = analyze(args.timestamps, args.metadata,
                             expected_graphics_sha256=args.expected_graphics_sha256,
                             max_idle_age_ms=args.max_idle_age_ms, idle_csv=args.idle_csv)
        else:
            captures = {scene: getattr(args, scene.replace("-", "_")) for scene in SCENES
                        if getattr(args, scene.replace("-", "_")) is not None}
            report = suite(captures, expected_graphics_sha256=args.expected_graphics_sha256)
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, ValueError) as error:
        print(f"window_fps: {error}", file=sys.stderr)
        return 2
    if args.command == "measure" and args.metadata is None:
        return 0
    return {"pass": 0, "fail": 1, "unverified": 2}[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
