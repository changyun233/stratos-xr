#!/usr/bin/env python3
"""Summarize local live-probe.sh watch logs, one process launch per file."""

import argparse
import json
import math
from pathlib import Path
import re


MEMORY_FIELDS = (
    "avail_MiB", "swap_free_MiB", "game_anon_MiB", "game_swap_MiB",
    "steam_anon_MiB", "steam_swap_MiB",
)
COUNTERS = ("cpu_ms", "runnable_ms", "vfs_done")
INTEGER_FIELDS = ("age_s", *MEMORY_FIELDS, *COUNTERS)
HEADER = ("time", *INTEGER_FIELDS, "vfs_last_s", "report_age_s", "frame", "cpuset", "cpus")
MAX_GAP_S = 6  # The watch loop sleeps five seconds and does work before each sample.


def integer(raw, field, line):
    if raw == "-" and field != "age_s":
        return None
    if not re.fullmatch(r"[0-9]{1,20}", raw):
        raise ValueError(f"line {line}: invalid {field}")
    return int(raw)


def duration(raw, line):
    if raw == "-":
        return None
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw):
        raise ValueError(f"line {line}: invalid vfs_last_s")
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"line {line}: invalid vfs_last_s")
    return value


def read_watch(data):
    """Return unique numeric samples in capture order and dropped-row counts."""
    lines = data.splitlines()
    dropped_tail = int(bool(lines and lines[-1].strip() and not data.endswith("\n")))
    if dropped_tail:
        lines.pop()

    seen_header = False
    samples = {}
    duplicates = 0
    previous_age = -1
    previous_counters = {}
    for line, raw in enumerate(lines, 1):
        columns = raw.split()
        if not columns:
            continue
        if tuple(columns) == HEADER:
            seen_header = True
            continue
        if not seen_header:
            raise ValueError(f"line {line}: expected the watch header")
        if len(columns) != len(HEADER):
            raise ValueError(f"line {line}: expected {len(HEADER)} watch columns")

        sample = {field: integer(value, field, line)
                  for field, value in zip(INTEGER_FIELDS, columns[1:])}
        sample["vfs_last_s"] = duration(columns[1 + len(INTEGER_FIELDS)], line)
        if not sample["vfs_done"] and sample["vfs_last_s"] is not None:
            raise ValueError(f"line {line}: vfs_last_s requires a positive vfs_done")

        age = sample["age_s"]
        if age in samples:
            if samples[age] != sample:
                raise ValueError(f"line {line}: conflicting samples at age_s {age}")
            duplicates += 1
            continue
        if age <= previous_age:
            raise ValueError(f"line {line}: age_s decreased")
        for field in COUNTERS:
            value = sample[field]
            if value is not None:
                if value < previous_counters.get(field, 0):
                    raise ValueError(f"line {line}: {field} decreased")
                previous_counters[field] = value
        samples[age] = sample
        previous_age = age
    if not samples:
        raise ValueError("expected at least one complete watch sample")
    return list(samples.values()), duplicates, dropped_tail


def window(first, last):
    def delta(field):
        before, after = first[field], last[field]
        return after - before if before is not None and after is not None else None

    return {
        "start_age_s": first["age_s"],
        "end_age_s": last["age_s"],
        "wall_s": last["age_s"] - first["age_s"],
        "cpu_delta_ms": delta("cpu_ms"),
        "runnable_delta_ms": delta("runnable_ms"),
    }


def vfs_observations(samples):
    previous = None
    for sample in samples:
        done = sample["vfs_done"]
        if done is None:
            continue
        prior_done = previous["vfs_done"] if previous else None
        if done != prior_done:
            yield sample, {
                "vfs_done": done,
                "first_observed_age_s": sample["age_s"],
                "prior_observed_age_s": previous["age_s"] if previous else None,
                "prior_vfs_done": prior_done,
                "vfs_last_s": sample["vfs_last_s"],
                "cpu_ms": sample["cpu_ms"],
                "runnable_ms": sample["runnable_ms"],
            }
        previous = sample


def memory_extreme(samples, fields, select):
    points = []
    for sample in samples:
        parts = [sample[field] for field in fields]
        if None not in parts:
            points.append({"value_MiB": sum(parts), "age_s": sample["age_s"]})
    return select(points, key=lambda point: point["value_MiB"], default=None)


def summarize(data, max_gap_s=MAX_GAP_S):
    if max_gap_s <= 0:
        raise ValueError("max_gap_s must be positive")
    samples, duplicates, dropped_tail = read_watch(data)
    first, last = samples[0], samples[-1]
    phases, observations = [], []
    start = first
    for sample, observation in vfs_observations(samples):
        observations.append(observation)
        if sample is not start:
            phases.append(window(start, sample))
            start = sample
    if last is not start:
        phases.append(window(start, last))

    gaps = [{"start_age_s": left["age_s"], "end_age_s": right["age_s"],
             "wall_s": right["age_s"] - left["age_s"]}
            for left, right in zip(samples, samples[1:])]
    observed_done = observations[-1]["vfs_done"] if observations else None
    missing_groups = (None if observed_done is None else
                      observed_done - sum(point["vfs_done"] > 0 for point in observations))
    return {
        "samples": len(samples),
        "observed_window": window(first, last),
        "vfs_observations": observations,
        "phases": phases,
        "memory": {
            "min_available": memory_extreme(samples, ("avail_MiB",), min),
            "min_swap_free": memory_extreme(samples, ("swap_free_MiB",), min),
            "peak_game_anon_plus_swap": memory_extreme(samples, MEMORY_FIELDS[2:4], max),
            "peak_steam_anon_plus_swap": memory_extreme(samples, MEMORY_FIELDS[4:6], max),
        },
        "coverage": {
            "duplicate_rows": duplicates,
            "dropped_unterminated_rows": dropped_tail,
            "gap_threshold_s": max_gap_s,
            "max_sample_gap_s": max((gap["wall_s"] for gap in gaps), default=None),
            "sample_gaps": [gap for gap in gaps if gap["wall_s"] > max_gap_s],
            "unobserved_vfs_groups": missing_groups,
            "missing_samples_by_field": {
                **{field: sum(sample[field] is None for sample in samples)
                   for field in (*MEMORY_FIELDS, *COUNTERS)},
                "vfs_last_s": sum(sample["vfs_last_s"] is None for sample in samples
                                  if sample["vfs_done"]),
            },
        },
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=("Output is a JSON array in input order. Ages are the watch's integer-second "
                "process ages. Wall time spans the first and last complete samples. VFS counts "
                "use their first observed samples, with the last known lower count as a bound. "
                "vfs_last_s is the last completed command's duration reported by the VFS file. "
                "Phase deltas use cumulative main-thread readings at the observed endpoints. "
                "Memory extrema are sampled and use sums from the same row. Null marks missing "
                "data. A missing VFS duration is counted only for a positive completion count. "
                "Repeated ages with identical numeric readings are counted once. Conflicting ages, "
                "decreasing ages or cumulative counters, and malformed complete rows are errors."),
    )
    parser.add_argument("logs", nargs="+", type=Path, metavar="LOG",
                        help="UTF-8 watch log, one launch per file")
    parser.add_argument("--max-gap-s", type=int, default=MAX_GAP_S,
                        help="report sample intervals above this threshold (default: %(default)s)")
    args = parser.parse_args()
    if args.max_gap_s <= 0:
        parser.error("--max-gap-s must be positive")

    results = []
    for number, path in enumerate(args.logs, 1):
        try:
            data = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            parser.error(f"input {number}: cannot read a UTF-8 watch log")
        try:
            summary = summarize(data, args.max_gap_s)
        except ValueError as exc:
            parser.error(f"input {number}: {exc}")
        results.append({"input_number": number, **summary})
    print(json.dumps(results, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
