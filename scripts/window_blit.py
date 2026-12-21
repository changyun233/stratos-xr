#!/usr/bin/env python3
"""Measure sampled vkd3d GPU blits against scene and queue request boundaries.

The whitelist log contains no stream identity. --blit-source asserts that the
capture isolated one Wine PID, swap chain and creation tick before extraction.
Use the original WSI basename and keep each scene's hashed Present CSV beside
its scene.json. Scene and WSI boundaries use Wine QPC; durations use GPU time.
"""

import argparse
from bisect import bisect_left, bisect_right
import csv
import hashlib
from io import StringIO
import json
from pathlib import Path
import re
import statistics

if __package__:
    from . import window_fps as fps, window_wsi as wsi
else:
    import window_fps as fps
    import window_wsi as wsi


SAMPLE_EVERY = 31  # patches/vkd3d-proton/window-wsi.patch
STREAM = r"[1-9][0-9]{0,9}-[1-9][0-9]{0,9}-(?:0|[1-9][0-9]{0,19})"
WSI_NAME = re.compile(rf"window-wsi-({STREAM})\.csv")
BLIT_LINE = re.compile(r"Window blit request ([0-9]{1,20}): ([0-9]{1,20}) GPU ns\.")


def complete_lines(stream, label):
    for number, line in enumerate(stream, 1):
        if not line.endswith("\n"):
            raise ValueError(f"Unterminated {label} row {number}")
        yield line


def read_gpu_samples(stream):
    samples = {}
    for number, line in enumerate(complete_lines(stream, "GPU blit"), 1):
        match = BLIT_LINE.fullmatch(line.rstrip("\r\n"))
        if not match:
            raise ValueError(f"Malformed whitelisted GPU blit row {number}")
        request = fps.parse_uint(match[1], "GPU blit request")
        duration = fps.parse_uint(match[2], "GPU blit duration")
        if not request or request % SAMPLE_EVERY:
            raise ValueError(f"GPU blit request {request} is outside the 1-in-{SAMPLE_EVERY} sampling cadence")
        if request in samples:
            raise ValueError(f"Duplicate GPU blit request {request}; source may contain mixed or repeated data")
        samples[request] = duration
    return samples


def read_queue(path, blit_source):
    name = WSI_NAME.fullmatch(path.name)
    parts = blit_source.split("-")
    if not name or name[1] != blit_source or not re.fullmatch(STREAM, blit_source):
        raise ValueError("WSI filename must match --blit-source Wine PID, swap chain and creation tick")
    if int(parts[0]) > 0xFFFFFFFF or int(parts[1]) > 0x7FFFFFFF or int(parts[2]) > fps.MAX_U64:
        raise ValueError("Wine PID, swap chain or creation tick is out of range")
    with path.open(encoding="ascii", newline="") as stream:
        queue = [row for role, row in wsi.read(complete_lines(stream, "WSI")) if role == "queue"]
    if not queue:
        raise ValueError("No WSI queue rows")
    return queue


def read_scene_presents(metadata_path, metadata, blit_source):
    if metadata.get("source") != "vkd3d-present" or metadata.get("timestamp_clock", fps.VKD3D_CLOCK) != fps.VKD3D_CLOCK:
        raise ValueError("Scene must use the native vkd3d Wine QPC clock")
    path = metadata_path.with_name(f"window-present-{blit_source}.csv")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError("Scene has no readable Present CSV with the matching Wine PID, swap chain and creation tick") from exc
    if hashlib.sha256(raw).hexdigest() != metadata.get("timestamp_file_sha256"):
        raise ValueError("Scene Present CSV SHA-256 mismatch")
    presents, header = fps.read_presents(StringIO(raw.decode("ascii")))
    if header != fps.VKD3D_HEADER or not presents[0].sequence:
        raise ValueError("Scene requires native, positive Present request sequences")
    fps.select_window(presents, metadata)
    return presents


def analyze_scene(queue, samples, presents, start, end):
    overlapping = [row for row in queue if row["start_ns"] < end and start < row["end_ns"]]
    complete = [row for row in overlapping if not row["partial"] and
                start <= row["start_ns"] and row["end_ns"] <= end]
    if not complete:
        raise ValueError("No complete WSI queue buckets contained in the scene window")
    sequences = [present.sequence for present in presents]
    eligible = []
    sampled_requests = 0
    for row in complete:
        first, last = row["first_request"], row["last_request"]
        left, right = bisect_left(sequences, first), bisect_right(sequences, last)
        matched = presents[left:right]
        if (len(matched) != row["successful_present"] or
                any(not row["start_ns"] <= present.timestamp_ns <= row["end_ns"] for present in matched)):
            raise ValueError(f"WSI/Present sequence count or clock disagrees for queue requests {first}–{last}")
        sampled_requests += last // SAMPLE_EVERY - (first - 1) // SAMPLE_EVERY
        eligible.extend(present.sequence for present in matched if present.sequence % SAMPLE_EVERY == 0)

    durations = sorted(samples[request] for request in eligible if request in samples)
    missing = len(eligible) - len(durations)
    covered_ns = sum(row["end_ns"] - row["start_ns"] for row in complete)
    return {
        "start_ns": start, "end_ns": end,
        "queue_bounds_ns": [queue[0]["start_ns"], queue[-1]["end_ns"]],
        "included_bounds_ns": [complete[0]["start_ns"], complete[-1]["end_ns"]],
        "covered_ns": covered_ns,
        "uncovered_ns": end - start - covered_ns,
        "complete_queue_buckets": len(complete),
        "excluded_overlapping_buckets": len(overlapping) - len(complete),
        "scheduled_sample_requests": sampled_requests,
        "excluded_without_successful_present": sampled_requests - len(eligible),
        "expected_paired_samples": len(eligible),
        "missing_gpu_samples": missing,
        "count": len(durations),
        "median_ns": statistics.median(durations) if durations else None,
        "p95_ns": durations[fps.ceiling_fraction(len(durations), 95, 100) - 1] if durations else None,
        "average_ns": statistics.mean(durations) if durations else None,
        "rejection_reason": None if durations else "No GPU records match the eligible successful Present requests",
    }


def analyze(blit_path, wsi_path, blit_source, scenes):
    queue = read_queue(wsi_path, blit_source)
    with blit_path.open(encoding="ascii", newline="") as stream:
        samples = read_gpu_samples(stream)
    reports = []
    android_pid = None
    for path in scenes:
        result = {}
        try:
            metadata = fps.read_metadata(path)
            scene = metadata.get("scene")
            if not isinstance(scene, str) or not scene:
                raise ValueError("Expected a scene name")
            result["scene"] = scene
            pid = metadata.get("pid")  # Android PID is distinct from the Wine PID in the CSV basename.
            if type(pid) is not int or not 0 < pid <= fps.MAX_U64:
                raise ValueError("Expected a positive Android PID in the scene")
            if android_pid is not None and android_pid != pid:
                raise ValueError("Scene Android PID differs from the preceding matched capture")
            presents = read_scene_presents(path, metadata, blit_source)
            result.update(analyze_scene(queue, samples, presents, metadata["start_ns"], metadata["end_ns"]))
            android_pid = pid
        except (OSError, ValueError) as exc:
            result.update(count=0, median_ns=None, p95_ns=None, average_ns=None, rejection_reason=str(exc))
        reports.append(result)
    return {
        "stream": blit_source,
        "clock": fps.VKD3D_CLOCK,
        "blit_identity_basis": "caller-attested single-stream whitelist export",
        "gpu_log_records": len(samples),
        "gpu_records_outside_wsi_requests": sum(
            not queue[0]["first_request"] <= request <= queue[-1]["last_request"] for request in samples
        ),
        "sampling_period_requests": SAMPLE_EVERY,
        "notes": [
            "Durations come from the sampled blit GPU timestamps, read on later image-slot reuse.",
            "A missing eligible sample may reflect query availability, an unreused slot, dropped output or a shorter export.",
            "This diagnostic does not estimate unsampled blits or frame time.",
        ],
        "scenes": reports,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blit_log", type=Path, help="ASCII Window blit request whitelist lines")
    parser.add_argument("wsi_csv", type=Path, help="window-wsi-WINEPID-CHAIN-TICK.csv")
    parser.add_argument("--blit-source", required=True, metavar="WINEPID-CHAIN-TICK",
                        help="assert the independently isolated source of this whitelist export")
    parser.add_argument("--scene-json", type=Path, action="append", required=True,
                        help="scene.json beside its original Present CSV (repeatable)")
    args = parser.parse_args(argv)
    try:
        report = analyze(args.blit_log, args.wsi_csv, args.blit_source, args.scene_json)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return 2 if any(scene["rejection_reason"] for scene in report["scenes"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
