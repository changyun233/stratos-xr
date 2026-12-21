#!/usr/bin/env python3
"""Compare per-role WSI buckets around Wine input-age or manual QPC boundaries.

For one or more scene JSONs, use --idle CSV --age-ms 60000 --scene-json JSON.
For manual comparisons, repeat --window LABEL START_NS END_NS and --split-ns NS
in the same order. Requests and call durations on different roles can overlap.
"""

import argparse
import csv
from dataclasses import asdict, dataclass
import json
from pathlib import Path

if __package__:
    from . import window_fps as fps, window_idle as idle, window_wsi as wsi
else:
    import window_fps as fps
    import window_idle as idle
    import window_wsi as wsi


SECOND = idle.SECOND
MILLISECOND = idle.MILLISECOND


@dataclass(frozen=True)
class Window:
    label: str
    start_ns: int
    end_ns: int

    def __post_init__(self):
        if not self.label or not 0 <= self.start_ns < self.end_ns <= fps.MAX_U64:
            raise ValueError("Expected a label and increasing Wine QPC bounds")


def continuous_runs(observations, window, max_gap_ns):
    """Use only adjacent, visible target observations inside the requested window."""
    run = []
    for observation in observations:
        if observation.timestamp_ns < window.start_ns:
            continue
        if observation.timestamp_ns > window.end_ns:
            break
        usable = (observation.foreground and observation.thread_focus and not observation.minimized
                  and observation.last_input_age_ms is not None)
        spacing_gap = run and observation.timestamp_ns - run[-1].timestamp_ns > max_gap_ns
        if run and (not usable or spacing_gap):
            yield run
            run = []
        if usable:
            run.append(observation)
    if run:
        yield run


def input_reset(before, after, max_gap_ns):
    # A drop near UINT32_MAX can be TickCount wrapping, so exclude that case.
    return (after.last_input_age_ms < before.last_input_age_ms
            and before.last_input_age_ms + max_gap_ns // MILLISECOND < idle.UINT32_MAX)


def idle_boundaries(observations, window, age_ms, max_gap_ns):
    boundaries = []
    for run in continuous_runs(observations, window, max_gap_ns):
        if age_ms is None:
            changes = [i for i in range(1, len(run)) if input_reset(run[i - 1], run[i], max_gap_ns)]
        else:
            changes = [i for i in range(1, len(run)) if (run[i - 1].last_input_age_ms >= age_ms)
                       != (run[i].last_input_age_ms >= age_ms)]
        for j, i in enumerate(changes):
            before, after = run[i - 1], run[i]
            if age_ms is not None and after.last_input_age_ms < age_ms:
                continue
            begin = run[changes[j - 1] if j else 0].timestamp_ns
            end = run[changes[j + 1] - 1 if j + 1 < len(changes) else -1].timestamp_ns
            boundaries.append({
                "kind": "input-age-threshold" if age_ms is not None else "input-age-drop",
                "age_ms": age_ms,
                "earliest_ns": before.timestamp_ns,
                "latest_ns": after.timestamp_ns,
                "available_start_ns": begin,
                "available_end_ns": end,
                "before_observation": asdict(before),
                "after_observation": asdict(after),
            })
    return boundaries


def source_bounds(rows):
    return [rows[0]["start_ns"], rows[-1]["end_ns"]] if rows else None


def overlap(row, start, end):
    return max(0, min(row["end_ns"], end) - max(row["start_ns"], start))


def role_segment(rows, start, end):
    included, discarded = [], []
    for row in rows:
        width = overlap(row, start, end)
        if not width:
            continue
        if not row["partial"] and start <= row["start_ns"] and row["end_ns"] <= end:
            included.append(row)
        else:
            discarded.append({
                "reason": "partial" if row["partial"] else "outside-boundary",
                "start_ns": row["start_ns"], "end_ns": row["end_ns"],
                "overlap_ns": width, "requests_in_bucket": row["requests"],
            })
    span = sum(row["end_ns"] - row["start_ns"] for row in included)
    result = {
        "source_ns": source_bounds(rows),
        "included_ns": source_bounds(included),
        "covered_ns": span,
        "uncovered_ns": end - start - span,
        "complete_buckets": len(included),
        "discarded_buckets": discarded,
        "requests": None,
        "requests_per_second": None,
        "sites": {},
    }
    if not included:
        return result

    def total(key):
        return sum(row[key] for row in included)

    requests = total("requests")
    duration_s = span / SECOND
    result.update({
        "first_request": included[0]["first_request"],
        "last_request": included[-1]["last_request"],
        "requests": requests,
        "requests_per_second": requests / duration_s,
        "successful_present": total("successful_present"),
        "successful_present_per_second": (total("successful_present") / duration_s
                                          if included[0]["role"] == "queue" else None),
        "done_timeouts": total("done_timeouts"),
        "sync": {key: total(key) for key in wsi.SYNC if total(key)},
        "requested_modes": {key: total(key) for key in wsi.MODES if total(key)},
    })
    for name in wsi.SITES:
        calls, ns = total(name + "_calls"), total(name + "_ns")
        result["sites"][name] = {
            "calls": calls, "total_ns": ns,
            "calls_per_request": calls / requests,
            "calls_per_second": calls / duration_s,
            "ms_per_request": ns / MILLISECOND / requests,
            "ms_per_call": ns / MILLISECOND / calls if calls else None,
            "peak_ms": max(row[name + "_max_ns"] for row in included) / MILLISECOND if calls else None,
        }
    return result


def role_delta(before, after):
    if before["requests"] is None or after["requests"] is None:
        return None
    fields = ("calls_per_second", "calls_per_request", "ms_per_request")
    return {
        "requests_per_second": after["requests_per_second"] - before["requests_per_second"],
        "successful_present_per_second": (after["successful_present_per_second"] - before["successful_present_per_second"]
                                          if before["successful_present_per_second"] is not None else None),
        "sites": {
            name: {field: after["sites"][name][field] - before["sites"][name][field] for field in fields}
            for name in wsi.SITES
        },
    }


def compare(grouped, boundary, before_ns=None, after_ns=None):
    lo, hi = boundary["earliest_ns"], boundary["latest_ns"]
    start, end = boundary["available_start_ns"], boundary["available_end_ns"]
    if before_ns is not None:
        start = max(start, lo - before_ns)
    if after_ns is not None:
        end = min(end, hi + after_ns)
    roles = {}
    for role, rows in grouped.items():
        before = role_segment(rows, start, lo)
        after = role_segment(rows, hi, end)
        roles[role] = {
            "before": before, "after": after,
            "after_minus_before": role_delta(before, after),
            "buckets_intersecting_uncertain_interval": [
                {"start_ns": row["start_ns"], "end_ns": row["end_ns"], "requests_in_bucket": row["requests"]}
                for row in rows if overlap(row, lo, hi)
            ],
        }
    return {
        "boundary": boundary,
        "boundary_uncertainty_ns": hi - lo,
        "requested_before_ns": [start, lo],
        "requested_after_ns": [hi, end],
        "roles": roles,
    }


def analyze(rows, windows, *, observations=None, age_ms=None, splits=None, edges="all",
            max_gap_ns=1500 * MILLISECOND, before_ns=None, after_ns=None):
    grouped = {role: [] for role in wsi.ROLES}
    for role, row in rows:
        grouped[role].append(dict(row, role=role))
    if not any(grouped.values()):
        raise ValueError("No WSI buckets in the source")
    if splits is None and observations is None:
        raise ValueError("A manual split or idle observations are required")
    if splits is not None and len(splits) != len(windows):
        raise ValueError("Provide one --split-ns in the same order as each comparison window")
    reports = []
    for index, window in enumerate(windows):
        if splits is not None:
            split = splits[index]
            if not window.start_ns < split < window.end_ns:
                raise ValueError(f"{window.label}: manual split must be strictly inside its window")
            boundaries = [{
                "kind": "manual", "earliest_ns": split, "latest_ns": split,
                "available_start_ns": window.start_ns, "available_end_ns": window.end_ns,
            }]
        else:
            boundaries = idle_boundaries(observations, window, age_ms, max_gap_ns)
        selected = boundaries[:1] if edges == "first" else boundaries[-1:] if edges == "last" else boundaries
        reports.append({
            "window": asdict(window),
            "boundaries_observed": len(boundaries),
            "comparisons": [compare(grouped, boundary, before_ns, after_ns) for boundary in selected],
        })
    return {
        "timestamp_clock": fps.VKD3D_CLOCK,
        "idle_selection": None if splits is not None else {
            "age_ms": age_ms, "max_adjacent_gap_ns": max_gap_ns, "edges": edges,
            "observations": len(observations),
            "observed_ns": [observations[0].timestamp_ns, observations[-1].timestamp_ns] if observations else None,
        },
        "windows": reports,
        "uncertainty": [
            "Idle boundaries are brackets of observed foreground and focused samples at probe resolution.",
            "Idle age is session-wide and focus queries are non-atomic; hidden input or focus changes can be missed.",
            "Each rate uses only complete buckets for that role. Partial and boundary buckets stay in the coverage record.",
            "Uncovered duration and discarded buckets describe selection bias. Exact per-request error remains unknown.",
            "WSI roles and call sites can overlap. Use window_fps.py for measured game FPS.",
        ],
    }


def cli_uint(value):
    try:
        return fps.parse_uint(value, "argument")
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def complete_lines(stream):
    for number, line in enumerate(stream, 1):
        if not line.endswith("\n"):
            raise ValueError(f"Unterminated WSI row {number}")
        yield line


def cli_windows(args, rows):
    if args.window:
        return [Window(label, fps.parse_uint(start, "window start"), fps.parse_uint(end, "window end"))
                for label, start, end in args.window]
    if args.scene_json:
        windows = []
        for path in args.scene_json:
            scene = fps.read_metadata(path)
            if scene.get("timestamp_clock", fps.VKD3D_CLOCK) != fps.VKD3D_CLOCK:
                raise ValueError(f"{path.name}: expected native Wine QPC scene times")
            start, end = scene.get("start_ns"), scene.get("end_ns")
            if type(start) is not int or type(end) is not int:
                raise ValueError(f"{path.name}: scene must provide numeric start_ns and end_ns")
            windows.append(Window(scene.get("scene") or path.stem, start, end))
        return windows
    if not rows:
        raise ValueError("No WSI buckets in the source")
    return [Window("source", min(row["start_ns"] for _, row in rows), max(row["end_ns"] for _, row in rows))]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wsi_csv", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--split-ns", action="append", type=cli_uint)
    source.add_argument("--idle", type=Path, help="same-Wine-session idle-window CSV")
    windows = parser.add_mutually_exclusive_group()
    windows.add_argument("--scene-json", action="append", type=Path)
    windows.add_argument("--window", nargs=3, action="append", metavar=("LABEL", "START_NS", "END_NS"))
    parser.add_argument("--age-ms", type=cli_uint, help="rising idle-age threshold; omit to locate input-age drops")
    parser.add_argument("--edge", choices=("all", "first", "last"), default="all")
    parser.add_argument("--max-idle-gap-ms", type=cli_uint, default=1500)
    parser.add_argument("--before-s", type=cli_uint, help="maximum seconds included before the boundary")
    parser.add_argument("--after-s", type=cli_uint, help="maximum seconds included after the boundary")
    args = parser.parse_args(argv)
    try:
        if args.age_ms is not None and (not args.idle or not 0 < args.age_ms <= idle.UINT32_MAX):
            raise ValueError("--age-ms requires --idle and a positive 32-bit age")
        if any(value == 0 for value in (args.max_idle_gap_ms, args.before_s, args.after_s)):
            raise ValueError("Gap and side-duration limits must be positive")
        with args.wsi_csv.open(encoding="ascii", newline="") as stream:
            rows = list(wsi.read(complete_lines(stream)))
        observations = None
        if args.idle:
            with args.idle.open(encoding="ascii", newline="") as stream:
                observations = idle.read_idle(stream)
        result = analyze(rows, cli_windows(args, rows), observations=observations, age_ms=args.age_ms,
                         splits=args.split_ns, edges=args.edge, max_gap_ns=args.max_idle_gap_ms * MILLISECOND,
                         before_ns=None if args.before_s is None else args.before_s * SECOND,
                         after_ns=None if args.after_s is None else args.after_s * SECOND)
        result["wsi_file"] = args.wsi_csv.name
        result["idle_file"] = args.idle.name if args.idle else None
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
