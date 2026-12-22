#!/usr/bin/env python3
"""Pair one vkd3d scratch CSV with its parent allocation CSV and summarize sampled idle bytes."""

import argparse
import csv
from pathlib import Path
import json
import re

if __package__:
    from . import window_alloc_report as alloc, window_budget as budget, window_pressure as pressure
else:
    import window_alloc_report as alloc
    import window_budget as budget
    import window_pressure as pressure


POOLS = ("storage", "indirect", "uniform")
POOL_COLUMNS = ("idle", "idle_B", "peak_idle", "peak_idle_B", "reuse", "created")
HEADER = ("timestamp_ns", "alloc_sample", "final", *(f"{pool}_{field}" for pool in POOLS for field in POOL_COLUMNS))
UINT64_MAX = pressure.MAX_U64
SECOND = pressure.SECOND
DEFAULT_TAIL_NS = 60 * SECOND
DEFAULT_GAP_NS = 7_500_000_000
NUMBER = re.compile(r"0|[1-9][0-9]{0,19}")
SUFFIX = re.compile(r"([1-9][0-9]{0,9})-([1-9][0-9]{0,9})-(0|[1-9][0-9]{0,19})[.]csv")


def check_names(scratch_path, allocation_path):
    prefix = "window-scratch-"
    match = SUFFIX.fullmatch(scratch_path.name.removeprefix(prefix))
    if not scratch_path.name.startswith(prefix) or not match:
        raise ValueError("expected the original window-scratch PID/device/tick filename")
    pid, stream, ticks = map(int, match.groups())
    if pid > 2**32 - 1 or stream > 2**31 - 1 or ticks > UINT64_MAX:
        raise ValueError("scratch filename counters exceed the writer's range")
    if allocation_path.name != "window-alloc-" + match[0]:
        raise ValueError("scratch and allocation filenames must have the same PID/device/tick suffix")


def pool_data(row, pool):
    return {field: row[f"{pool}_{field}"] for field in POOL_COLUMNS}


def combined(row):
    return sum(row[f"{pool}_idle_B"] for pool in POOLS)


def check_scratch_row(row, previous):
    if row["alloc_sample"] == 0 or row["final"] not in (0, 1):
        raise ValueError("invalid parent sample number or teardown flag")
    if previous and (previous["final"] or row["alloc_sample"] <= previous["alloc_sample"]
                     or row["timestamp_ns"] < previous["timestamp_ns"]):
        raise ValueError("nonmonotonic scratch timestamp/sample or row after final")
    for pool in POOLS:
        current = pool_data(row, pool)
        idle, size = current["idle"], current["idle_B"]
        peak, peak_size = current["peak_idle"], current["peak_idle_B"]
        if not (idle <= peak <= current["created"] and idle <= size <= peak_size and peak <= peak_size):
            raise ValueError(f"inconsistent {pool} current or peak counters")
        if bool(idle) != bool(size) or bool(peak) != bool(peak_size) or (current["reuse"] and not peak):
            raise ValueError(f"inconsistent {pool} cache count, size or reuse")
        if row["final"] and (idle or size):
            raise ValueError(f"final {pool} cache is not drained")
        if previous:
            before = pool_data(previous, pool)
            for field in ("peak_idle", "peak_idle_B", "reuse", "created"):
                if current[field] < before[field]:
                    raise ValueError(f"{pool} cumulative {field} went backwards")
            reused = current["reuse"] - before["reuse"]
            if not row["final"] and (before["idle"] - idle > reused or (not reused and size < before["idle_B"])):
                raise ValueError(f"{pool} idle count or bytes decreased without enough reuses")
    if combined(row) > UINT64_MAX:
        raise ValueError("combined idle bytes exceed the unsigned 64-bit range")


def scratch_rows(text):
    dropped = bool(text and not text.endswith("\n"))
    if dropped:
        text = text[:text.rfind("\n") + 1]
    lines = text.split("\n")
    if lines.pop(0).removesuffix("\r").split(",") != list(HEADER):
        raise ValueError("unexpected scratch CSV header")
    rows = []
    for index, line in enumerate(lines[:-1], 2):
        try:
            fields = line.removesuffix("\r").split(",")
            if len(fields) != len(HEADER) or any(not NUMBER.fullmatch(field) for field in fields):
                raise ValueError("expected 21 unsigned decimal fields")
            data = dict(zip(HEADER, map(int, fields)))
            if any(n > UINT64_MAX for n in data.values()):
                raise ValueError("field exceeds the unsigned 64-bit range")
            check_scratch_row(data, rows[-1] if rows else None)
        except ValueError as exc:
            raise ValueError(f"scratch row {index}: {exc}") from None
        rows.append(data)
    return rows, dropped


def validate_pair(scratch, allocation):
    # Parent CSV validation already guarantees consecutive numbering from 1.
    for row in scratch:
        i = row["alloc_sample"] - 1
        if i >= len(allocation):
            raise ValueError(f"scratch sample {i + 1} has no complete parent allocation row")
        parent = allocation[i]
        at = row["timestamp_ns"]
        if row["final"] != parent["final"]:
            raise ValueError(f"scratch sample {i + 1} does not match the parent teardown flag")
        if at < parent["timestamp_ns"] or (i + 1 < len(allocation) and at > allocation[i + 1]["timestamp_ns"]):
            raise ValueError(f"scratch sample {i + 1} is outside its parent QPC bracket")


def observed_row(row, allocation):
    if row is None:
        return None
    parent = allocation[row["alloc_sample"] - 1]
    return {
        "scratch_qpc_ns": row["timestamp_ns"], "alloc_sample": row["alloc_sample"], "final": bool(row["final"]),
        "combined_idle_B": combined(row),
        "pools": {pool: pool_data(row, pool) for pool in POOLS},
        "parent_alloc": {
            "qpc_ns": parent["timestamp_ns"], "live_B": parent["live_B"],
            "ordinary_live_B": parent["ordinary_live_B"], "peak_B": parent["peak_B"],
        },
    }


def observed_range(rows):
    return [rows[0]["timestamp_ns"], rows[-1]["timestamp_ns"]] if rows else None


def unpaired_ranges(scratch, last_allocation_sample):
    matched = [row["alloc_sample"] for row in scratch]
    return [[a + 1, b - 1] for a, b in zip([0, *matched], [*matched, last_allocation_sample + 1]) if b - a > 1]


def timing_gaps(rows, threshold):
    return [
        {"qpc_bounds_ns": [a["timestamp_ns"], b["timestamp_ns"]],
         "alloc_samples": [a["alloc_sample"], b["alloc_sample"]], "span_ns": b["timestamp_ns"] - a["timestamp_ns"]}
        for a, b in zip(rows, rows[1:]) if b["timestamp_ns"] - a["timestamp_ns"] > threshold
    ]


def peak(rows, allocation):
    # The teardown row is a sampled drain rather than a running occupancy observation.
    return observed_row(max((row for row in rows if not row["final"]), key=combined, default=None), allocation)


def summarize(scratch, allocation, *, tail_ns=DEFAULT_TAIL_NS, max_gap_ns=DEFAULT_GAP_NS,
              dropped_scratch=False, dropped_allocation=False):
    if not 0 < tail_ns <= UINT64_MAX or not 0 < max_gap_ns <= UINT64_MAX:
        raise ValueError("last-window length and gap threshold must be positive")
    validate_pair(scratch, allocation)
    alloc_first, alloc_last = allocation[0], allocation[-1]
    first, last = (scratch[0], scratch[-1]) if scratch else (None, None)
    alloc_final, scratch_final = bool(alloc_last["final"]), bool(last and last["final"])
    if scratch_final:
        termination = "paired_final"
    elif alloc_final:
        termination = "allocation_final_without_scratch_final"
    else:
        termination = "no_teardown_observed"
    end = max(alloc_last["timestamp_ns"], last["timestamp_ns"] if last else 0)
    start = max(0, end - tail_ns)
    selected = [row for row in scratch if start <= row["timestamp_ns"] <= end]
    selected_range = observed_range(selected)
    return {
        "clock": alloc.QPC,
        "termination": {
            "status": termination, "allocation_final": alloc_final, "scratch_final": scratch_final,
            "right_censored": not scratch_final,
            "unpaired_final_alloc_sample": alloc_last["sample"] if alloc_final and not scratch_final else None,
        },
        "allocation": {
            "rows": len(allocation), "qpc_bounds_ns": observed_range(allocation),
            "dropped_unterminated_row": dropped_allocation,
        },
        "scratch": {
            "rows": len(scratch), "qpc_bounds_ns": observed_range(scratch),
            "nonfinal_rows": len(scratch) - int(scratch_final),
            "matched_alloc_sample_bounds": [first["alloc_sample"], last["alloc_sample"]] if scratch else None,
            "observed_duration_ns": last["timestamp_ns"] - first["timestamp_ns"] if scratch else None,
            "dropped_unterminated_row": dropped_scratch,
            "leading_alloc_samples_without_scratch": first["alloc_sample"] - 1 if first else len(allocation),
            "trailing_alloc_samples_without_scratch": alloc_last["sample"] - last["alloc_sample"] if last else None,
            "unpaired_alloc_sample_ranges": unpaired_ranges(scratch, alloc_last["sample"]),
            "gap_threshold_ns": max_gap_ns, "timing_gaps": timing_gaps(scratch, max_gap_ns),
        },
        "latest_snapshot": observed_row(last, allocation),
        "sampled_combined_idle_peak": peak(scratch, allocation),
        "last_window": {
            "requested_duration_ns": tail_ns, "qpc_bounds_ns": [start, end],
            "scratch_rows": len(selected), "observed_qpc_bounds_ns": selected_range,
            "nonfinal_scratch_rows": sum(not row["final"] for row in selected),
            "unsampled_edge_ns": [selected_range[0] - start, end - selected_range[1]] if selected_range else None,
            "timing_gaps": timing_gaps(selected, max_gap_ns),
            "sampled_combined_idle_peak": peak(selected, allocation),
        },
        "notes": [
            "Each peak is the sum of idle bytes in one observed nonfinal snapshot.",
            "Per-pool cumulative peaks may come from different times. Scratch and parent allocations use distinct QPC reads.",
            "The parent samples more often. Idle bytes are unknown at unpaired sample numbers.",
            "Absent teardown can indicate early exit, an in-progress capture, or lost output.",
            "Byte values report Vulkan allocation sizes.",
        ],
    }


def analyze(scratch_path, allocation_path, *, tail_ns=DEFAULT_TAIL_NS, max_gap_ns=DEFAULT_GAP_NS):
    check_names(scratch_path, allocation_path)
    # A completed scratch row can only be written after its parent row.
    scratch, scratch_tail = scratch_rows(budget.snapshot(scratch_path, allow_append=True))
    allocation, allocation_tail = alloc.allocation_rows(budget.snapshot(allocation_path, allow_append=True))
    return summarize(scratch, allocation, tail_ns=tail_ns, max_gap_ns=max_gap_ns,
                     dropped_scratch=scratch_tail, dropped_allocation=allocation_tail)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch_csv", type=Path, help="window-scratch CSV with the original name")
    parser.add_argument("allocation_csv", type=Path, help="window-alloc CSV with the matching suffix")
    parser.add_argument("--last-seconds", default="60", metavar="SECONDS", help="trailing window ending at the capture's last QPC sample")
    parser.add_argument("--max-gap", default="7.5", metavar="SECONDS", help="observed scratch spacing to flag as a gap")
    args = parser.parse_args(argv)
    try:
        report = analyze(args.scratch_csv, args.allocation_csv,
                         tail_ns=pressure.seconds_ns(args.last_seconds), max_gap_ns=pressure.seconds_ns(args.max_gap))
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
