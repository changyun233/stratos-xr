#!/usr/bin/env python3
"""Check a local VKD3D_WINDOW_ALLOC_STATS CSV and print its latest counters."""

import argparse
import csv
from pathlib import Path


KINDS = ("ordinary", "chunk", "import")
TOTAL_FIELDS = (
    "timestamp_ns", "sample", "final", "pace_enabled", "pace_exhausted",
    "pace_started", "pace_finished", "pace_pending", "pace_reserved_ms",
    "pace_finished_ms", "pace_last_finish_ns", "live_B", "peak_B",
    "unmatched_frees",
)
KIND_FIELDS = ("allocs", "frees", "alloc_B", "free_B", "live_B", "peak_B")
HEADER = [*TOTAL_FIELDS, *(f"{kind}_{field}" for kind in KINDS for field in KIND_FIELDS)]
MONOTONIC = (
    "timestamp_ns", "pace_exhausted", "pace_started", "pace_finished",
    "pace_reserved_ms", "pace_finished_ms", "pace_last_finish_ns", "peak_B",
    "unmatched_frees", *(f"{kind}_{field}" for kind in KINDS
                         for field in KIND_FIELDS if field != "live_B"),
)
UINT64_MAX = (1 << 64) - 1


def check(path):
    previous = None
    with path.open(encoding="ascii", newline="") as source:
        reader = csv.reader(source, strict=True)
        if next(reader, None) != HEADER:
            raise ValueError("unexpected allocation CSV header")
        for data in reader:
            if len(data) != len(HEADER) or any(not value.isdecimal() or len(value) > 20 for value in data):
                raise ValueError(f"row {reader.line_num} must have {len(HEADER)} unsigned decimal fields")
            row = dict(zip(HEADER, map(int, data)))
            if any(value > UINT64_MAX for value in row.values()):
                raise ValueError(f"row {reader.line_num} exceeds the unsigned 64-bit range")
            if any(row[field] not in (0, 1) for field in ("final", "pace_enabled", "pace_exhausted")):
                raise ValueError(f"row {reader.line_num} has an invalid flag")
            if row["pace_started"] != row["pace_finished"] + row["pace_pending"]:
                raise ValueError(f"row {reader.line_num} has inconsistent wait counts")
            if row["pace_reserved_ms"] < row["pace_finished_ms"] or row["timestamp_ns"] < row["pace_last_finish_ns"]:
                raise ValueError(f"row {reader.line_num} has inconsistent wait timing")
            if not row["pace_enabled"] and (row["pace_started"] or row["pace_exhausted"]):
                raise ValueError(f"row {reader.line_num} reports pacing with pacing disabled")
            for kind in KINDS:
                allocs, frees, allocated, freed, live, peak = (row[f"{kind}_{field}"] for field in KIND_FIELDS)
                if frees > allocs or allocated != freed + live or not live <= peak <= allocated:
                    raise ValueError(f"row {reader.line_num} has inconsistent {kind} accounting")
            if not max(row[f"{kind}_peak_B"] for kind in KINDS) <= row["peak_B"] <= sum(
                    row[f"{kind}_peak_B"] for kind in KINDS):
                raise ValueError(f"row {reader.line_num} has an inconsistent total peak")
            if row["live_B"] != sum(row[f"{kind}_live_B"] for kind in KINDS) or row["live_B"] > row["peak_B"]:
                raise ValueError(f"row {reader.line_num} has inconsistent total bytes")
            if row["sample"] != (previous["sample"] + 1 if previous is not None else 1):
                raise ValueError(f"row {reader.line_num} has a nonconsecutive sample")
            if previous is not None and (previous["final"] or row["pace_enabled"] != previous["pace_enabled"] or
                    any(row[field] < previous[field] for field in MONOTONIC)):
                raise ValueError(f"row {reader.line_num} has a discontinuity between samples")
            previous = row
    if previous is None:
        raise ValueError("CSV contains no samples")
    return previous


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--require-final", action="store_true", help="require a normal teardown snapshot")
    args = parser.parse_args()
    try:
        latest = check(args.csv)
        if args.require_final and not latest["final"]:
            raise ValueError("last sample has no teardown marker")
    except UnicodeDecodeError:
        parser.error("expected a numeric ASCII allocation CSV")
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))
    print(" ".join(f"{field}={latest[field]}" for field in
                   ("sample", "final", "pace_enabled", "pace_exhausted",
                    "pace_pending", "live_B", "peak_B", "unmatched_frees")))


if __name__ == "__main__":
    main()
