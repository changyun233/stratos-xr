#!/usr/bin/env python3
"""Compare groups of geometry probe CSVs, with one sample per process."""

import argparse
import csv
from fractions import Fraction
from io import StringIO
import json
from pathlib import Path
from statistics import median
import sys


HEADER = ["phase", "batch", "passes", "ticks", "ticks_per_second", "covered", "position_sum"]


def read_process(path, data):
    rows = csv.DictReader(StringIO(data.decode("ascii"), newline=""))
    if rows.fieldnames != HEADER:
        raise ValueError(f"{path}: unexpected geometry CSV header")
    times = []
    frequencies = set()
    hot_passes = set()
    for batch, row in enumerate(rows):
        if None in row or any(not isinstance(row[key], str) or not row[key].isdecimal() for key in HEADER[1:]):
            raise ValueError(f"{path}: invalid fields in CSV row {batch + 2}")
        index, passes, ticks, frequency, covered, position_sum = (int(row[key]) for key in HEADER[1:])
        expected_phase = "hot" if batch else "first-call"
        if row["phase"] != expected_phase or batch != index or batch > 8:
            raise ValueError(f"{path}: expected one first-call row followed by consecutive hot batches")
        if not (1 <= passes <= 16 and ticks > 0 and frequency > 0) or (batch == 0 and passes != 1):
            raise ValueError(f"{path}: invalid pass count or timing")
        if (covered, position_sum) != (12927 * passes, 8092872 * passes):
            raise ValueError(f"{path}: coverage differs from the geometry reference")
        frequencies.add(frequency)
        if batch:
            hot_passes.add(passes)
        times.append(Fraction(ticks * 1_000_000, frequency * passes))
    if len(frequencies) != 1 or len(hot_passes) != 1:
        raise ValueError(f"{path}: expected a process with a consistent timer and hot workload")
    return times[0], median(times[1:]), (len(times) - 1, hot_passes.pop())


def compare_groups(groups, baseline, short_test):
    if len(groups) < 2 or baseline not in groups:
        raise ValueError("Provide at least two groups and select an existing baseline")
    seen = set()
    workload = None
    process_times = {}
    for name, paths in groups.items():
        processes = []
        for path in paths:
            data = path.read_bytes()
            normalized = data.replace(b"\r\n", b"\n").rstrip(b"\n")
            if normalized in seen:
                raise ValueError(f"{path}: repeated process CSV")
            seen.add(normalized)
            first, hot, shape = read_process(path, data)
            if workload is not None and workload != shape:
                raise ValueError(f"{path}: geometry comparisons require the same number of hot batches and passes")
            workload = shape
            processes.append((first, hot))
        process_times[name] = processes

    first_ref = median(first for first, _ in process_times[baseline])
    hot_ref = median(hot for _, hot in process_times[baseline])
    reports = {}
    for name, processes in process_times.items():
        first_median = median(first for first, _ in processes)
        hot_median = median(hot for _, hot in processes)
        reports[name] = {
            "process_count": len(processes),
            "first_call_median_us": float(first_median),
            "hot_median_us_per_pass": float(hot_median),
            "first_call_ratio_to_baseline": float(first_median / first_ref),
            "hot_ratio_to_baseline": float(hot_median / hot_ref),
            "processes": [{"first_call_us": float(first), "hot_median_us_per_pass": float(hot)}
                          for first, hot in processes],
        }
    return {"short_test": short_test, "baseline": baseline, "hot_batches_per_process": workload[0],
            "passes_per_hot_batch": workload[1], "groups": reports}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", action="append", nargs="+", required=True, metavar="NAME_OR_CSV",
                        help="Use --group NAME PROCESS.csv [PROCESS.csv ...] for each compiler option")
    parser.add_argument("--baseline", help="Group used for ratios (default is the first group)")
    parser.add_argument("--short-test", action="store_true", help="Mark the comparison as a short test")
    args = parser.parse_args(argv)
    groups = {}
    for name, *files in args.group:
        if not files or name in groups:
            parser.error("Every group needs a unique name and at least one process CSV")
        groups[name] = [Path(file) for file in files]
    try:
        report = compare_groups(groups, args.baseline or next(iter(groups)), args.short_test)
    except (OSError, ValueError) as error:
        print(f"geometry-summary: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
