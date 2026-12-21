#!/usr/bin/env python3
"""Align a native Present CSV with scheduler and UID GPU periods in local traces."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

if __package__:
    from .window_fps import read_presents
else:
    from window_fps import read_presents


SQL_DIR = Path(__file__).resolve().parents[1] / "tools/xr"
SECOND_NS = 1_000_000_000


@dataclass(frozen=True)
class Selection:
    pid: int
    uid: int
    main_tid: int | None = None
    render_tids: tuple[int, ...] = ()
    other_uids: tuple[int, ...] = ()
    start_ns: int | None = None
    end_ns: int | None = None
    refresh_hz: float | None = None
    wake_min_ns: int = 20_000_000
    other_wake_min_ns: int = 5_000_000

    @property
    def targets(self):
        return (self.pid if self.main_tid is None else self.main_tid, *self.render_tids)


def query(tool, trace, sql, legacy=False):
    if legacy:
        # The subcommand dispatcher also scans argv for flags. Start the SQL
        # argument with whitespace so a leading SQL comment stays SQL.
        result = subprocess.run([tool, "--query-string", "\n" + sql, str(trace)], capture_output=True, text=True)
    else:
        result = subprocess.run([tool, "query", "--format", "csv", "-f", "-", str(trace)], input=sql, capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"{trace}: trace_processor query failed: {result.stderr.strip()}")
    return list(csv.DictReader(StringIO(result.stdout)))


def optional_int(value):
    if value in (None, "", "[NULL]"):
        return None
    return int(value)


def clock_offset(snapshots, clock, max_drift_ns):
    offsets = {row["clock_name"]: [int(row["min_offset_ns"]), int(row["max_offset_ns"])] for row in snapshots}
    selected = offsets.get(clock)
    if selected is None:
        raise ValueError(f"trace lacks clock snapshots for {clock}")
    if selected[1] - selected[0] > max_drift_ns:
        raise ValueError(f"{clock} to trace clock offset changes by more than {max_drift_ns} ns")
    return sum(selected) // 2, offsets


def thread_intervals(rows, selection):
    tracks = defaultdict(list)
    threads = {}
    for row in rows:
        utid, tid = int(row["utid"]), int(row["tid"])
        start, end = int(row["ts"]), int(row["ts"]) + int(row["dur"])
        threads[utid] = {"tid": tid, "pid": optional_int(row["pid"]), "name": row["name"]}
        tracks[utid].append((start, end, row["state"], optional_int(row["waker_tid"]), row["waker_name"]))
    targets = {}
    for tid in selection.targets:
        found = [utid for utid, thread in threads.items() if thread["tid"] == tid]
        if not found:
            targets[tid] = None
            continue
        if len(found) != 1 or threads[found[0]]["pid"] not in (None, selection.pid):
            raise ValueError(f"cannot uniquely attribute scheduler coverage for TID {tid} to PID {selection.pid}")
        targets[tid] = found[0]
    return tracks, threads, targets


def covered_states(intervals, start, end):
    durations = Counter()
    through = start
    for a, b, state, _, _ in intervals:
        if a >= end:
            break
        if b <= start:
            continue
        first, last = max(a, start), min(b, end)
        if first != through or first >= last:
            return None
        durations[state] += last - first
        through = last
    return dict(durations) if through == end else None


def present_intervals(presents, times, start, end):
    first = bisect_right(times, start) - 1
    last = bisect_left(times, end)
    if first < 0 or last >= len(times):
        return None, "Present CSV does not bracket both boundaries"
    if any(presents[i].sequence != presents[i - 1].sequence + 1 for i in range(first + 1, last + 1)):
        return None, "Present sequence is discontinuous"
    intervals = [times[i + 1] - times[i] for i in range(first, last)
                 if 2 * start <= times[i] + times[i + 1] < 2 * end]
    return (intervals, None) if intervals else (None, "no Present interval is centered in the window")


def cadence(intervals, refresh):
    ordered = sorted(intervals)
    n = len(ordered)
    tail = (n + 3) // 4
    result = {"intervals": n, "average_fps": n * SECOND_NS / sum(ordered),
              "p75_frame_time_ns": ordered[(3 * n + 3) // 4 - 1],
              "slowest_25_percent_fps": tail * SECOND_NS / sum(ordered[-tail:])}
    if refresh is not None:
        result["nominal_refresh_slots"] = dict(sorted(Counter(round(d * refresh / SECOND_NS) for d in ordered).items()))
    return result


def overlapping_periods(periods):
    overlaps = set()
    furthest = None
    for index, (start, end, _) in enumerate(periods):
        if end is None or start is None or start >= end:
            continue
        if furthest is not None and start < periods[furthest][1]:
            overlaps.update((index, furthest))
        if furthest is None or end > periods[furthest][1]:
            furthest = index
    return overlaps


def wake_summary(tracks, threads, targets, times, start, end, selection):
    edges = {}
    candidate_tids = {thread["tid"] for thread in threads.values() if thread["pid"] in (None, selection.pid)}
    connected = set(targets) | {thread["tid"] for thread in threads.values() if thread["pid"] == selection.pid}
    for utid, intervals in tracks.items():
        if threads[utid]["tid"] not in candidate_tids:
            continue
        # A worker can begin inside the segment. Skip ambiguous overlapping
        # state rows without requiring the worker to cover the entire segment.
        clipped = [(max(a, start), min(b, end)) for a, b, *_ in intervals if a < end and b > start]
        if any(left[1] > right[0] for left, right in zip(clipped, clipped[1:])):
            continue
        threshold = selection.wake_min_ns if utid in targets.values() else selection.other_wake_min_ns
        for a, b, state, waker_tid, waker_name in intervals:
            if state != "S" or a < start or b > end or b - a < threshold or waker_tid is None:
                continue
            key = utid, waker_tid, waker_name
            edge = edges.setdefault(key, {"sleeper": threads[utid], "waker_tid": waker_tid, "waker_name": waker_name,
                                          "count": 0, "sleep_ns": 0, "presents_during_wait": Counter()})
            edge["count"] += 1
            edge["sleep_ns"] += b - a
            edge["presents_during_wait"][bisect_left(times, b) - bisect_left(times, a)] += 1
    adjacent = defaultdict(set)
    for edge in edges.values():
        sleeper, waker = edge["sleeper"]["tid"], edge["waker_tid"]
        if waker in candidate_tids:
            adjacent[sleeper].add(waker)
            adjacent[waker].add(sleeper)
    pending = list(connected)
    while pending:
        tid = pending.pop()
        new = adjacent[tid] - connected
        connected.update(new)
        pending.extend(new)
    return sorted((edge for edge in edges.values() if edge["sleeper"]["tid"] in connected),
                  key=lambda edge: (edge["sleeper"]["tid"], -edge["sleep_ns"], edge["waker_tid"]))


def analyze_windows(presents, gpu_rows, thread_rows, bounds, offset_ns, selection):
    if not presents or any(p.sequence is None for p in presents):
        raise ValueError("Present clock alignment requires sequenced Present data")
    minimum, maximum = bounds
    a = selection.start_ns if selection.start_ns is not None else minimum
    b = selection.end_ns if selection.end_ns is not None else maximum
    if not 0 <= minimum <= a < b <= maximum:
        raise ValueError("selected time range must lie inside the trace BOOTTIME bounds")
    times = [p.timestamp_ns + offset_ns for p in presents]
    tracks, threads, targets = thread_intervals(thread_rows, selection)
    periods, extras = [], defaultdict(list)
    for row in gpu_rows:
        start, end, active = (optional_int(row[key]) for key in ("start_ns", "end_ns", "active_ns"))
        uid = int(row["uid"])
        if uid == selection.uid:
            periods.append((start, end, active))
        elif None not in (start, end, active) and 0 <= active <= end - start:
            extras[start, end, uid].append(active)
    periods.sort(key=lambda period: (period[0] is None, period[0]))
    overlaps = overlapping_periods(periods)
    accepted, rejected, groups = [], [], []
    for index, (start, end, active) in enumerate(periods):
        row = {"start_ns": start, "end_ns": end}
        if None in (start, end, active) or not 0 <= start < end or not 0 <= active <= end - start:
            issue = "invalid GPU period"
        elif index in overlaps:
            issue = "overlapping GPU periods"
        elif start < a or end > b:
            issue = "GPU period lies outside the selected trace range"
        else:
            intervals, issue = present_intervals(presents, times, start, end)
            if issue is None:
                by_thread = {tid: covered_states(tracks.get(utid, []), start, end) for tid, utid in targets.items()}
                if any(states is None for states in by_thread.values()):
                    issue = "scheduler states do not cover the whole window without a gap or overlap"
        if issue:
            rejected.append({**row, "reason": issue})
            continue
        auxiliary = {}
        for uid in selection.other_uids:
            values = extras.get((start, end, uid), [])
            auxiliary[uid] = values[0] if len(values) == 1 else None
        row.update({"gpu_active_ns": active, "auxiliary_gpu_active_ns": auxiliary,
                    "thread_state_ns": by_thread, "present": cadence(intervals, selection.refresh_hz)})
        if not accepted or accepted[-1]["end_ns"] != start or not groups:
            groups.append([])
        groups[-1].append((row, intervals))
        accepted.append(row)

    segments = []
    for group in groups:
        start, end = group[0][0]["start_ns"], group[-1][0]["end_ns"]
        totals = {tid: Counter() for tid in targets}
        for row, _ in group:
            for tid, states in row["thread_state_ns"].items():
                totals[tid].update(states)
        auxiliary = {}
        for uid in selection.other_uids:
            counts = [row["auxiliary_gpu_active_ns"][uid] for row, _ in group]
            auxiliary[uid] = sum(counts) if all(value is not None for value in counts) else None
        segments.append({"start_ns": start, "end_ns": end, "window_count": len(group),
                         "gpu_active_ns": sum(row["gpu_active_ns"] for row, _ in group),
                         "auxiliary_gpu_active_ns": auxiliary,
                         "thread_state_ns": {tid: dict(counts) for tid, counts in totals.items()},
                         "present": cadence([item for _, intervals in group for item in intervals], selection.refresh_hz),
                         "wake_edges": wake_summary(tracks, threads, targets, times, start, end, selection)})
    return {"range_ns": [a, b], "threads": {tid: threads.get(utid, {"tid": tid, "pid": None, "name": None})
                                           for tid, utid in targets.items()},
            "windows": accepted, "rejected_windows": rejected, "contiguous_segments": segments}


def nonnegative(value):
    number = int(value)
    if number < 0 or number >= 1 << 63:
        raise argparse.ArgumentTypeError("expected a nonnegative 63-bit integer")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("traces", type=Path, nargs="+")
    parser.add_argument("--pid", type=nonnegative, required=True, help="Android game PID, also the default main TID")
    parser.add_argument("--main-tid", type=nonnegative)
    parser.add_argument("--render-tid", type=nonnegative, action="append", default=[])
    parser.add_argument("--uid", type=nonnegative, required=True, help="UID for GPU work periods")
    parser.add_argument("--gpu", type=nonnegative, default=1)
    parser.add_argument("--other-uid", type=nonnegative, action="append", default=[])
    parser.add_argument("--clock", choices=("RAW", "BOOTTIME", "MONOTONIC"), default="RAW")
    parser.add_argument("--max-clock-drift-ns", type=nonnegative, default=1_000_000)
    parser.add_argument("--start-ns", type=nonnegative, help="earliest whole GPU period in trace clock")
    parser.add_argument("--end-ns", type=nonnegative, help="latest whole GPU period in trace clock")
    parser.add_argument("--refresh-hz", type=float, help="optional frequency for nominal pacing-slot distribution")
    parser.add_argument("--wake-glob", action="append", help="extra thread name GLOB for wake edges, repeatable")
    parser.add_argument("--wake-min-ns", type=nonnegative, default=20_000_000, help="minimum target-thread sleep")
    parser.add_argument("--other-wake-min-ns", type=nonnegative, default=5_000_000)
    parser.add_argument("--trace-processor", default="trace_processor")
    parser.add_argument("--legacy-query", action="store_true", help="use classic trace_processor --query-string")
    args = parser.parse_args(argv)
    selection = Selection(args.pid, args.uid, args.main_tid, tuple(args.render_tid), tuple(args.other_uid),
                          args.start_ns, args.end_ns, args.refresh_hz, args.wake_min_ns, args.other_wake_min_ns)
    if not args.pid or not all(selection.targets) or len(set(selection.targets)) != len(selection.targets):
        parser.error("PID and selected TIDs must be positive and the selected TIDs distinct")
    if args.refresh_hz is not None and not 0 < args.refresh_hz < float("inf"):
        parser.error("--refresh-hz must be finite and positive")
    if args.uid in args.other_uid or len(set(args.other_uid)) != len(args.other_uid):
        parser.error("GPU UIDs must be distinct")
    clock = "MONOTONIC_RAW" if args.clock == "RAW" else args.clock
    all_reports = []
    try:
        with args.csv.open(encoding="ascii") as source:
            presents, _ = read_presents(source)
        for path in args.traces:
            if not path.is_file():
                raise ValueError(f"expected a local trace file: {path}")

            def run(sql):
                return query(args.trace_processor, path, sql, args.legacy_query)

            bounds, = run("SELECT start_ts, end_ts FROM trace_bounds")
            snapshots = run("SELECT clock_name, min(ts-clock_value) AS min_offset_ns, max(ts-clock_value) AS max_offset_ns "
                            "FROM clock_snapshot WHERE clock_name IN ('BOOTTIME','MONOTONIC','MONOTONIC_RAW') GROUP BY clock_name")
            offset, clocks = clock_offset(snapshots, clock, args.max_clock_drift_ns)
            uids = ",".join(map(str, (args.uid, *args.other_uid)))
            gpu_sql = (SQL_DIR / "window_gpu_periods.sql").read_text().replace("__GPU_ID__", str(args.gpu)).replace("__UIDS__", uids)
            globs = args.wake_glob if args.wake_glob is not None else ["WSI swapchain*", "vkd3d*"]
            wake_threads = " OR ".join("t.name GLOB '" + pattern.replace("'", "''") + "'" for pattern in globs) or "0"
            thread_sql = ((SQL_DIR / "window_thread_states.sql").read_text()
                          .replace("__TIDS__", ",".join(map(str, selection.targets))).replace("__WAKE_THREADS__", wake_threads))
            report = analyze_windows(presents, run(gpu_sql), run(thread_sql),
                                     (int(bounds["start_ts"]), int(bounds["end_ts"])), offset, selection)
            all_reports.append({"trace": str(path), "gpu": args.gpu, "uid": args.uid, "present_clock": clock,
                                "trace_minus_present_offset_ns": offset, "clock_snapshot_offsets_ns": clocks, **report})
        print(json.dumps(all_reports, indent=2))
    except (ValueError, OSError) as error:
        print(f"window_trace: {error}", file=sys.stderr)
        return 2
    return 0 if all(report["windows"] for report in all_reports) else 2


if __name__ == "__main__":
    sys.exit(main())
