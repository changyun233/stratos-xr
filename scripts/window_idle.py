#!/usr/bin/env python3
"""Align Wine idle observations with native 1080p Presents for diagnosis."""

import argparse
from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass
import hashlib
from io import StringIO
import json
from pathlib import Path
import re
from statistics import median
import sys

if __package__:
    from . import window_fps as fps
else:
    import window_fps as fps


SECOND = fps.NANOSECONDS
MILLISECOND = 1_000_000
IDLE_HEADER = "timestamp_ns,foreground,thread_focus,minimized,last_input_age_ms"
PRESENT_NAME = re.compile(r"window-present-([0-9]+)-[0-9]+-[0-9]+\.csv")
UINT32_MAX = (1 << 32) - 1
PLATEAU_SECONDS = 10
MAX_WINDOW_NS = 24 * 60 * 60 * SECOND


@dataclass(frozen=True)
class Observation:
    timestamp_ns: int
    foreground: bool
    thread_focus: bool
    minimized: bool
    last_input_age_ms: int | None


def read_idle(lines):
    source = iter(lines)
    header = next(source, "")
    if header.rstrip("\r\n") != IDLE_HEADER:
        raise ValueError(f"idle CSV must begin with {IDLE_HEADER}")
    observations = []
    for number, raw in enumerate(source, 2):
        where = f"idle line {number}"
        fields = raw.rstrip("\r\n").split(",")
        if not raw.endswith("\n") or len(fields) != 5:
            raise ValueError(f"{where}: incomplete or invalid CSV row")
        timestamp, foreground, focus, minimized, raw_age = fields
        stamp = fps.parse_uint(timestamp, f"{where} timestamp_ns")
        if observations and stamp <= observations[-1].timestamp_ns:
            raise ValueError(f"{where}: timestamp_ns must strictly increase")
        flags = (foreground, focus, minimized)
        if any(flag not in ("0", "1") for flag in flags):
            raise ValueError(f"{where}: state flags must be 0 or 1")
        age = fps.parse_uint(raw_age, f"{where} last_input_age_ms") if raw_age else None
        if (age is not None and age > UINT32_MAX) or (foreground == "1") != (age is not None):
            raise ValueError(f"{where}: input age must be a 32-bit value exactly when foreground is 1")
        observations.append(Observation(stamp, foreground == "1", focus == "1", minimized == "1", age))
    return observations


def observation_context(idle, timestamps, start, end, max_gap):
    if idle is None:
        return {"coverage": "not-provided", "observations": []}
    first = bisect_left(timestamps, start)
    last = bisect_left(timestamps, end)
    left = bisect_right(timestamps, start) - 1
    right = last
    before = idle[left] if left >= 0 else None
    after = idle[right] if right < len(idle) else None
    interior = idle[first:last]
    # The endpoint samples constrain coverage but do not turn observations into durations.
    context = idle[max(left, 0):right + 1]
    gaps = [(a.timestamp_ns, b.timestamp_ns) for a, b in zip(context, context[1:])
            if b.timestamp_ns - a.timestamp_ns > max_gap]
    if not before or not after:
        coverage = "unbracketed"
    elif gaps:
        coverage = "spacing-gap"
    else:
        coverage = "bracketed"
    return {
        "coverage": coverage,
        "at_or_before_start": asdict(before) if before else None,
        "at_or_after_end": asdict(after) if after else None,
        "observation_gaps_ns": gaps,
        "observations": [asdict(row) for row in interior],
        "bracketing_state_values": {
            key: sorted({getattr(row, key) for row in context})
            for key in ("foreground", "thread_focus", "minimized")
        },
    }


def present_bucket(presents, timestamps, start, end):
    first = bisect_left(timestamps, start)
    last = bisect_left(timestamps, end)
    # Each interval is assigned once, by the timestamp of its ending Present.
    indices = range(max(first, 1), last)
    intervals = [timestamps[index] - timestamps[index - 1] for index in indices]
    return {
        "present_count": last - first,
        "interval_count": len(intervals),
        "coverage": "bracketed" if timestamps[0] <= start and end <= timestamps[-1] else "unbracketed",
        "intervals_ns": intervals,
        "min_interval_ns": min(intervals, default=None),
        "median_interval_ns": median(intervals) if intervals else None,
        "max_interval_ns": max(intervals, default=None),
        "sequence_gaps": sum(presents[index].sequence - presents[index - 1].sequence - 1
                             for index in indices),
    }


def qualifies(bucket):
    cadence = bucket["present"]
    center = cadence["median_interval_ns"]
    return (bucket["end_ns"] - bucket["start_ns"] == SECOND
            and cadence["coverage"] == "bracketed"
            and center is not None and 95 * MILLISECOND <= center <= 105 * MILLISECOND)


def first_cadence(buckets, idle, idle_timestamps, max_gap):
    length = 0
    for index, bucket in enumerate(buckets):
        length = length + 1 if qualifies(bucket) else 0
        if length < PLATEAU_SECONDS:
            continue
        first = index + 1 - PLATEAU_SECONDS
        start, end = buckets[first]["start_ns"], bucket["end_ns"]
        # The first qualifying bucket locates the measured cadence at only one-second resolution.
        previous = buckets[first - 1]["present"] if first else None
        context = observation_context(idle, idle_timestamps, start, end, max_gap)
        return {
            "start_ns": start,
            "end_ns": end,
            "first_qualifying_bucket_ns": [start, buckets[first]["end_ns"]],
            "left_censored": previous is None or previous["coverage"] != "bracketed"
                             or previous["median_interval_ns"] is None,
            "previous_bucket_median_ns": previous["median_interval_ns"] if previous else None,
            "sequence_gaps": sum(b["present"]["sequence_gaps"] for b in buckets[first:index + 1]),
            "idle": context,
        }
    return None


def diagnose(presents, idle, start, end, max_gap=1_500 * MILLISECOND):
    if not 0 <= start < end <= fps.MAX_U64:
        raise ValueError("expected increasing analysis boundaries in Wine QPC nanoseconds")
    if end - start > MAX_WINDOW_NS:
        raise ValueError("analysis must not exceed 24 hours of per-second rows; check timestamp units")
    if max_gap <= 0:
        raise ValueError("maximum idle gap must be positive")
    timestamps = [row.timestamp_ns for row in presents]
    idle_timestamps = [row.timestamp_ns for row in idle or ()]
    first = max(0, bisect_right(timestamps, start) - 1)
    last = bisect_left(timestamps, end)
    sizes = presents[first:last + 1]
    if sizes and any(row.buffer_size != fps.TARGET_SIZE or row.surface_size != fps.TARGET_SIZE
                     for row in sizes):
        raise ValueError("expected 1920x1080 WSI surface and swap-chain buffers throughout the analysis")
    buckets = []
    for left in range(start, end, SECOND):
        right = min(left + SECOND, end)
        buckets.append({
            "start_ns": left,
            "end_ns": right,
            "present": present_bucket(presents, timestamps, left, right),
            "idle": observation_context(idle, idle_timestamps, left, right, max_gap),
        })
    return {
        "timestamp_clock": fps.VKD3D_CLOCK,
        "start_ns": start,
        "end_ns": end,
        "present_log_ns": [timestamps[0], timestamps[-1]],
        "idle_log_ns": [idle_timestamps[0], idle_timestamps[-1]] if idle_timestamps else None,
        "max_idle_gap_ns": max_gap,
        "first_cadence_95_to_105_ms_for_10_seconds": first_cadence(buckets, idle, idle_timestamps, max_gap),
        "seconds": buckets,
    }


def select_bounds(presents, idle, metadata, start, end):
    if (start is None) != (end is None):
        raise ValueError("--start-ns and --end-ns are required together")
    if metadata is not None:
        lower, upper = metadata.get("start_ns"), metadata.get("end_ns")
        if type(lower) is not int or type(upper) is not int or not 0 <= lower < upper <= fps.MAX_U64:
            raise ValueError("scene metadata requires increasing start_ns and end_ns")
        if start is None:
            return lower, upper
        if not lower <= start < end <= upper:
            raise ValueError("explicit bounds must be contained in the scene metadata window")
    if start is not None:
        return start, end
    start, end = presents[0].timestamp_ns, presents[-1].timestamp_ns
    if idle:
        start, end = max(start, idle[0].timestamp_ns), min(end, idle[-1].timestamp_ns)
        if start >= end:
            raise ValueError("Present and idle CSVs do not overlap in Wine QPC; check the capture session")
    return start, end


def scene_evidence(metadata, digest, expected_graphics):
    if metadata is None:
        return {"scene": None, "graphics_sha256": None, "timestamp_file_sha256": digest,
                "issues": ["fixed graphics metadata was not supplied"]}
    issues = fps.capture_issues(metadata, fps.VKD3D_HEADER, None, [fps.TARGET_SIZE], [fps.TARGET_SIZE])
    if metadata.get("timestamp_file_sha256") != digest:
        issues.append("timestamp file SHA-256 does not match scene metadata")
    if expected_graphics is not None and metadata.get("graphics_sha256") != expected_graphics:
        issues.append("graphics SHA-256 does not match the expected baseline")
    return {"scene": metadata.get("scene"), "graphics_sha256": metadata.get("graphics_sha256"),
            "timestamp_file_sha256": digest, "expected_graphics_sha256": expected_graphics, "issues": issues}


def cli_uint(text):
    try:
        return fps.parse_uint(text, "argument")
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("present", type=Path, help="native vkd3d window-present CSV")
    parser.add_argument("idle", nargs="?", type=Path, help="idle-window CSV from the same Wine session")
    parser.add_argument("--scene-json", type=Path, help="window_fps scene evidence for this Present file")
    parser.add_argument("--expected-graphics-sha256", help="independently recorded desktop graphics baseline")
    parser.add_argument("--start-ns", type=cli_uint, help="first bucket start in the Wine QPC clock")
    parser.add_argument("--end-ns", type=cli_uint, help="exclusive end in the Wine QPC clock")
    parser.add_argument("--wine-pid", type=cli_uint, help="Wine PID actually passed to the idle probe")
    parser.add_argument("--idle-exit-code", type=cli_uint, help="recorded exit code of the idle probe")
    parser.add_argument("--max-idle-gap-ms", type=cli_uint, default=1500, help="maximum expected observation gap")
    opts = parser.parse_args(argv)
    try:
        if opts.expected_graphics_sha256 is not None:
            if not fps.is_sha256(opts.expected_graphics_sha256):
                raise ValueError("expected graphics SHA-256 must be a lowercase digest")
            if opts.scene_json is None:
                raise ValueError("a graphics baseline comparison requires --scene-json")
        if opts.idle is None and (opts.wine_pid is not None or opts.idle_exit_code is not None):
            raise ValueError("--wine-pid and --idle-exit-code apply to an idle probe log")
        match = PRESENT_NAME.fullmatch(opts.present.name)
        wine_pid = fps.parse_uint(match[1], "Present file Wine PID") if match else None
        if opts.wine_pid is not None and (not 0 < opts.wine_pid <= UINT32_MAX or opts.wine_pid != wine_pid):
            raise ValueError("probe Wine PID does not match the native Present filename")
        raw = opts.present.read_bytes()
        presents, header = fps.read_presents(StringIO(raw.decode("ascii")))
        if header != fps.VKD3D_HEADER:
            raise ValueError("the native vkd3d Present CSV is required")
        idle = read_idle(StringIO(opts.idle.read_text(encoding="ascii"))) if opts.idle else None
        metadata = fps.read_metadata(opts.scene_json) if opts.scene_json else None
        start, end = select_bounds(presents, idle, metadata, opts.start_ns, opts.end_ns)
        report = diagnose(presents, idle, start, end, opts.max_idle_gap_ms * MILLISECOND)
        report["scene_evidence"] = scene_evidence(metadata, hashlib.sha256(raw).hexdigest(), opts.expected_graphics_sha256)
        report["idle_probe"] = {
            "present_filename_wine_pid": wine_pid,
            "declared_probe_wine_pid": opts.wine_pid,
            "exit_code": opts.idle_exit_code,
            "capture_context_supplied": opts.idle is not None and opts.wine_pid is not None and opts.idle_exit_code == 0,
        }
        report["uncertainty"] = [
            "Wine session and probe exit status come from the capture context; idle CSV has no identity fields.",
            "Window and input observations are non-atomic, and only describe sampled instants.",
            "Last input age is session-wide and may wrap; its values are left as recorded.",
            "The cadence is evaluated in one-second buckets and does not resolve the physical onset.",
        ]
        print(json.dumps(report, indent=2))
        return 0
    except (OSError, ValueError) as error:
        print(f"window_idle: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
