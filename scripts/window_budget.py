#!/usr/bin/env python3
"""Align numeric vkd3d allocation logs to Android pressure snapshots by file offset."""

import argparse
from bisect import bisect_right
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import sys

if __package__:
    from . import window_pressure as pressure
else:
    import window_pressure as pressure


BUDGET_FIELDS = ("inode", "end_byte", "event", "type", "size_kib",
                 "total_mib", "budget_mib", "usage_mib")
REQUIRED = {"begin": set(), "alloc": {"type", "size_kib", "total_mib"},
            "free": {"type", "total_mib"}, "heap": {"type", "total_mib", "budget_mib", "usage_mib"}}
NUMERIC = BUDGET_FIELDS[3:]
KIB_PER_MIB = 1024
PACE_START_KIB = 480 * KIB_PER_MIB
PACE_END_KIB = 2048 * KIB_PER_MIB
PACE_RATE_KIB = 96 * KIB_PER_MIB
PACE_CREDIT_KIB = 64 * KIB_PER_MIB
PACE_CREDIT_NS = (PACE_CREDIT_KIB * pressure.SECOND + PACE_RATE_KIB - 1) // PACE_RATE_KIB
NS_PER_MS = 1_000_000


@dataclass(frozen=True)
class Event:
    end_byte: int
    event: str
    type: int | None
    size_kib: int | None
    total_mib: int | None
    budget_mib: int | None
    usage_mib: int | None


@dataclass(frozen=True)
class FileMark:
    index: int
    inode: int
    size: int


def snapshot(path, *, allow_append=False):
    """Read at most the bytes already present when open, retrying obvious rewrites."""
    for _ in range(3):
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            data = stream.read(before.st_size)
            after = os.fstat(stream.fileno())
            if len(data) != before.st_size or after.st_size < before.st_size:
                continue
            if before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns:
                return data.decode("ascii")
            if allow_append and after.st_size > before.st_size:
                stream.seek(0)
                if stream.read(before.st_size) == data and os.fstat(stream.fileno()).st_size >= after.st_size:
                    return data.decode("ascii")
    raise ValueError(f"{path.name} changed while reading; rerun with a complete numeric export")


def read_budget(text):
    rows, dropped_tail = pressure.table(text, BUDGET_FIELDS)
    if tuple(text.splitlines()[0].split()) != BUDGET_FIELDS:
        raise ValueError("unexpected numeric budget export columns")
    inode, previous = None, 0
    events = []
    begins = []
    for row in rows:
        current = pressure.value(row, "inode")
        end_byte = pressure.value(row, "end_byte")
        event = row["event"]
        if not current or (inode is not None and current != inode):
            raise ValueError("the numeric export must contain one open file inode")
        if end_byte is None or end_byte <= previous:
            raise ValueError("numeric export line-end offsets must strictly increase")
        if event not in REQUIRED:
            raise ValueError(f"unknown budget event {event!r}")
        values = {key: pressure.value(row, key) for key in NUMERIC}
        if {key for key, value in values.items() if value is not None} != REQUIRED[event]:
            raise ValueError(f"invalid fields for budget event {event}")
        inode, previous = current, end_byte
        if event == "begin":
            begins.append(len(events))
        events.append(Event(end_byte, event, **values))
    if not begins or begins[0] != 0:
        raise ValueError("the numeric export must start with a complete begin row")
    return inode, events[begins[-1]:], dropped_tail, begins[-1]


def read_pressure(text):
    samples, dropped_tail = pressure.read_pressure(text)
    rows, _ = pressure.table(text, ("uptime_s", "budget_inode", "budget_bytes"))
    marks = []
    for index, row in enumerate(rows):
        inode, size = pressure.value(row, "budget_inode"), pressure.value(row, "budget_bytes")
        if inode == 0 or (inode is None) != (size is None):
            raise ValueError(f"pressure line {index + 2}: expected both inode and byte count or both missing")
        if inode is not None:
            marks.append(FileMark(index, inode, size))
    if not marks:
        raise ValueError("pressure log has no budget inode and byte count samples")
    return samples, marks, dropped_tail


def latest_epoch(marks):
    first, previous, reason = 0, None, "start-unobserved"
    for i, mark in enumerate(marks[1:], 1):
        before = marks[i - 1]
        if before.inode != mark.inode or before.size > mark.size:
            first, previous = i, before
            reason = "inode-change" if before.inode != mark.inode else "truncation"
    return marks[first:], previous, reason


def file_windows(marks, previous, reason):
    yield previous, marks[0], reason
    quiet_start = last = marks[0]
    for mark in marks[1:]:
        if mark.size != last.size:
            if quiet_start != last:
                yield quiet_start, last, "no-growth"
            yield last, mark, "growth"
            quiet_start = mark
        last = mark
    if quiet_start != last:
        yield quiet_start, last, "no-growth"


def endpoint(samples, mark, created):
    if mark is None:
        return None
    return {**samples[mark.index].endpoint(created), "inode": mark.inode, "size_bytes": mark.size}


def pressure_window(samples, first_index, last_index, created, max_gap):
    points = samples[first_index:last_index + 1]
    pairs = list(zip(points, points[1:]))
    return {
        "samples": len(points),
        "gaps": [pressure.interval(a, b, created) for a, b in pairs if b.uptime_ns - a.uptime_ns > max_gap],
        "metrics": {name: pressure.summarize_metric(name, points, pairs, created, max_gap)
                    for name in pressure.GAUGES + pressure.COUNTERS},
    }


def memory_summary(events):
    types, heaps = {}, {}
    for event in events:
        if event.event in ("alloc", "free"):
            entry = types.setdefault(event.type, {
                "latest_total_mib": None, "peak_total_mib": 0,
                "successful_allocations": 0, "free_events": 0, "largest_successful_allocation": None,
            })
            entry["latest_total_mib"] = event.total_mib
            entry["peak_total_mib"] = max(entry["peak_total_mib"], event.total_mib)
            if event.event == "alloc":
                entry["successful_allocations"] += 1
                largest = entry["largest_successful_allocation"]
                if largest is None or event.size_kib > largest["size_kib"]:
                    entry["largest_successful_allocation"] = asdict(event)
            else:
                entry["free_events"] += 1
        if event.event == "heap":
            entry = heaps.setdefault(event.type, {"latest": None, "peak_usage": None, "lowest_budget": None})
            row = asdict(event)
            entry["latest"] = row
            if entry["peak_usage"] is None or event.usage_mib > entry["peak_usage"]["usage_mib"]:
                entry["peak_usage"] = row
            if entry["lowest_budget"] is None or event.budget_mib < entry["lowest_budget"]["budget_mib"]:
                entry["lowest_budget"] = row
    return {
        "types": types, "heaps": heaps,
        "sum_observed_type_totals_mib": sum(item["latest_total_mib"] for item in types.values()) if types else None,
    }


def analyze(samples, marks, inode, events, created, max_gap, expected_truncation=None):
    current, previous, reason = latest_epoch(marks)
    first, last = current[0], current[-1]
    if first.inode != inode:
        raise ValueError("numeric export inode does not match the latest pressure file epoch")
    if created and reason != "start-unobserved" and samples[first.index].uptime().latest_ns < created.earliest_ns:
        raise ValueError("observed budget epoch predates the recorded game process")
    if expected_truncation is not None and (reason != "truncation"
                                            or (previous.size, first.size) != expected_truncation):
        raise ValueError("latest pressure file epoch does not have the expected same-inode truncation")
    offsets = [event.end_byte for event in events]
    exported_through = offsets[-1]
    windows = []
    type_totals, heaps = {}, {}
    seen = 0
    known_indices = {mark.index for mark in current}
    if previous is not None:
        known_indices.add(previous.index)
    for left, right, label in file_windows(current, previous, reason):
        until = bisect_right(offsets, right.size)
        new = events[seen:until]
        seen = until
        for event in new:
            if event.event in ("alloc", "free"):
                type_totals[event.type] = event.total_mib
            if event.event == "heap":
                heaps[event.type] = asdict(event)
        start_index = left.index if left is not None else right.index
        system = pressure_window(samples, start_index, right.index, created, max_gap)
        unknown_marks = sum(index not in known_indices for index in range(start_index, right.index + 1))
        if right.size < offsets[0]:
            coverage = "before-selected-begin"
        elif right.size > exported_through:
            coverage = "beyond-exported-offset"
        else:
            coverage = "covered-through-end"
        windows.append({
            "kind": label,
            "before": endpoint(samples, left, created),
            "after": endpoint(samples, right, created),
            "event_end_byte_lower_exclusive": left.size if label in ("growth", "no-growth") else 0,
            "event_end_byte_upper_inclusive": right.size,
            "export_coverage": coverage,
            "missing_file_samples": unknown_marks,
            "event_alignment": ("left-unbounded" if left is None else
                                "gap" if unknown_marks or system["gaps"] else "bracketed"),
            "events": [asdict(event) for event in new],
            "type_activity_in_window": memory_summary(new)["types"],
            "latest_observed_type_totals_mib": dict(sorted(type_totals.items())),
            "latest_observed_heaps": dict(sorted(heaps.items())),
            "pressure": system,
        })
    return {
        "epoch": {
            "kind": reason, "previous": endpoint(samples, previous, created),
            "first": endpoint(samples, first, created), "last": endpoint(samples, last, created),
            "older_pressure_samples": first.index,
            "trailing_pressure_samples_without_file_mark": len(samples) - last.index - 1,
        },
        "numeric_begin_end_byte": events[0].end_byte,
        "exported_through_end_byte": exported_through,
        "max_pressure_gap_s": max_gap / pressure.SECOND,
        "observed_in_pressure_prefix": memory_summary(events[:seen]),
        "numeric_export_summary": memory_summary(events),
        "events_beyond_last_pressure_size": [asdict(event) for event in events[seen:]],
        "pressure_after_last_file_mark": (pressure_window(samples, last.index, len(samples) - 1, created, max_gap)
                                          if last.index < len(samples) - 1 else None),
        "windows": windows,
    }


def replay_pace(report):
    """Emulate window_pace_reserve in log order with one serialized proxy caller."""
    if report["events_beyond_last_pressure_size"] or any(
            window["export_coverage"] != "covered-through-end" or window["event_alignment"] != "bracketed"
            for window in report["windows"]):
        raise ValueError("pace replay requires a complete numeric prefix and contiguous file brackets")

    cumulative = tracked = charged = 0
    last_ns = debt_ns = simulated_ns = 0
    spent_ms = maximum_ms = delayed = oversized = 0
    rows = []
    for window in report["windows"]:
        arrival_ns = pressure.seconds_ns(str(window["after"]["uptime_s"]))
        starting_ms = spent_ms
        group_charged = group_delayed = group_count = 0
        for event in window["events"]:
            if event["event"] != "alloc":
                continue
            size = event["size_kib"]
            cumulative += size
            group_count += 1
            oversized += size > PACE_CREDIT_KIB
            simulated_ns = max(arrival_ns, simulated_ns)
            if not size or tracked >= PACE_END_KIB or spent_ms >= 20_000:
                continue
            start = max(tracked, PACE_START_KIB)
            tracked = min(tracked + size, PACE_END_KIB)
            amount = tracked - start
            if amount <= 0:
                continue
            group_charged += amount
            debt_ns = max(0, debt_ns - (simulated_ns - last_ns)) + amount * pressure.SECOND // PACE_RATE_KIB
            last_ns = simulated_ns
            excess = max(0, debt_ns - PACE_CREDIT_NS)
            wait_ms = min((excess + NS_PER_MS - 1) // NS_PER_MS, 750, 20_000 - spent_ms)
            simulated_ns += wait_ms * NS_PER_MS
            spent_ms += wait_ms
            delayed += wait_ms > 0
            group_delayed += wait_ms > 0
            maximum_ms = max(maximum_ms, wait_ms)
        if group_count:
            charged += group_charged
            rows.append({
                "before": window["before"], "after": window["after"],
                "cumulative_successful_allocations_kib": cumulative,
                "charged_kib": group_charged, "delayed_requests": group_delayed,
                "requested_sleep_ms": spent_ms - starting_ms,
                "last_admission_delay_ms": (simulated_ns - arrival_ns) / NS_PER_MS,
            })
    return {
        "model": "All logged successes are eligible; arrivals are grouped at file-size upper samples and serialized.",
        "observed_successful_allocations_kib": cumulative,
        "charged_kib": charged,
        "oversized_logged_successes": oversized,
        "delayed_requests": delayed,
        "max_requested_sleep_ms": maximum_ms,
        "total_requested_sleep_ms": spent_ms,
        "allocation_groups": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("budget", type=Path, help="numeric output from window-budget.sh")
    parser.add_argument("pressure", type=Path, help="watch-window-pressure.sh --budget log")
    parser.add_argument("--boot-record", type=Path, help="PICO startup JSON for the same capture")
    parser.add_argument("--expect-truncation", nargs=2, type=int, metavar=("OLD_BYTES", "NEW_BYTES"),
                        help="verify the last same-inode decrease before doing the analysis")
    parser.add_argument("--max-gap", default="2.5", help="maximum pressure sample gap in seconds")
    parser.add_argument("--pace-replay", action="store_true", help="simulate the window-pace candidate on logged successes")
    opts = parser.parse_args(argv)
    try:
        gap = pressure.seconds_ns(opts.max_gap)
        if gap <= 0:
            raise ValueError("--max-gap must be positive")
        expected = tuple(opts.expect_truncation) if opts.expect_truncation else None
        if expected is not None and not 0 <= expected[1] < expected[0] <= pressure.MAX_U64:
            raise ValueError("--expect-truncation requires decreasing unsigned byte counts")
        created = pressure.read_creation(opts.boot_record.read_text()) if opts.boot_record else None
        inode, events, budget_tail, discarded = read_budget(snapshot(opts.budget))
        samples, marks, pressure_tail = read_pressure(snapshot(opts.pressure, allow_append=True))
        if created and samples[-1].uptime().latest_ns < created.earliest_ns:
            raise ValueError("pressure log predates the recorded game process")
        result = analyze(samples, marks, inode, events, created, gap, expected)
        if opts.pace_replay:
            if budget_tail or discarded:
                raise ValueError("pace replay requires a complete export with one begin marker")
            result["pace_replay"] = replay_pace(result)
        result.update({
            "discarded_numeric_rows_before_last_begin": discarded,
            "ignored_unterminated_budget_row": budget_tail,
            "ignored_unterminated_pressure_row": pressure_tail,
            "uncertainty": [
                "Offsets bound observed file growth. The file stat precedes each recorded uptime and writes can be buffered.",
                "An unchanged length does not establish that no allocations occurred.",
                "Heap capacity, driver usage and budget, and sums of rounded vkd3d type totals measure distinct quantities.",
                "Pressure counters are device-wide. Offset alignment alone does not attribute reclaim or kills to the game.",
            ],
        })
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError) as error:
        print(f"window_budget: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
