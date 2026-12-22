#!/usr/bin/env python3
"""Diagnose successful game Presents during startup, using saved evidence only."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

if __package__:
    from . import boot_compare as boot, boot_stages as stages, window_alloc_clock as clocks, window_fps as fps
else:
    import boot_compare as boot, boot_stages as stages, window_alloc_clock as clocks, window_fps as fps

QPC = fps.VKD3D_CLOCK
BOOTTIME = stages.CLOCK
SECOND = stages.SECOND
PRESENT_NAME = re.compile(r"window-present-([1-9][0-9]{0,9})-[1-9][0-9]{0,9}-[0-9]{1,20}\.csv")
PHASES = ("vfs4", "post_vfs4")
CLOCK_GAP_NS = 120 * SECOND
OFFSET_WIDTH_NS = SECOND


def file_identity(name, data, record, scene, bounds):
    match = PRESENT_NAME.fullmatch(name)
    if match is None:
        raise ValueError("expected the original window-present Wine PID, swapchain and tick filename")
    digest = sha256(data).hexdigest()
    pid, tick, _ = stages.identity(record)
    if scene is not None:
        if (not isinstance(scene, dict) or type(scene.get("schema_version")) is not int
                or scene["schema_version"] != 1 or scene.get("source") != "vkd3d-present"
                or scene.get("process") != "FlightSimulator2024.exe" or scene.get("timestamp_clock", QPC) != QPC
                or scene.get("timestamp_file_sha256") != digest or scene.get("pid") != pid):
            raise ValueError("scene evidence does not bind the original Present bytes and this game")
        video = scene.get("hardware_video")
        for label in ("start", "end"):
            part = video.get(label) if isinstance(video, dict) else None
            if (not isinstance(part, dict) or part.get("verified") is not True
                    or part.get("pid") != pid or part.get("start_ticks") != tick):
                raise ValueError("scene lacks matching captured PID and start tick at both ends")
    if bounds is not None:
        if (not isinstance(bounds, dict) or type(bounds.get("schema_version")) is not int
                or bounds["schema_version"] != 1 or bounds.get("pid") != pid or bounds.get("start_ticks") != tick
                or bounds.get("present_file") != name or bounds.get("present_sha256") != digest):
            raise ValueError("startup bounds do not bind this launch, Present filename and bytes")
    if scene is None and bounds is None:
        raise ValueError("provide captured scene evidence or a same-launch startup bounds record")
    return match.group(1), digest


def explicit_phases(record):
    clock = record.get("clock")
    data = record.get("stages")
    if clock not in (QPC, BOOTTIME) or not isinstance(data, dict) or not data or not set(data) <= set(PHASES):
        raise ValueError("startup bounds need a supported clock and named vfs4/post_vfs4 stages")
    phases = {}
    for name in PHASES:
        if name not in data:
            continue
        phase = data[name]
        if not isinstance(phase, dict) or set(phase) != {"start", "end"}:
            raise ValueError(f"{name} needs start and end bounds")
        start, end = (boot.read_bounds(phase[key], f"{name} {key}") for key in ("start", "end"))
        if end.latest_ns <= start.earliest_ns:
            raise ValueError(f"{name} ends before it starts")
        phases[name] = start, end
    if len(phases) == 2 and phases["vfs4"][1].latest_ns > phases["post_vfs4"][0].earliest_ns:
        # Both phases can share the same uncertain transition, never the same guaranteed time.
        if phases["vfs4"][1] != phases["post_vfs4"][0]:
            raise ValueError("startup phases have overlapping transitions")
    return clock, phases


def watch_phases(text, run, last_seen):
    points, _ = stages.read_watch(text, run.process_created)
    phases = {}
    if "vfs4_completed" in points:
        finish = boot.Bounds(**points["vfs4_completed"]["bounds"])
        if "vfs3_completed" in points:
            phases["vfs4"] = boot.Bounds(**points["vfs3_completed"]["bounds"]), finish
        terminal = last_seen or run.menu_ready
        if terminal is not None:
            phases["post_vfs4"] = finish, terminal
    return BOOTTIME, phases


def clock_bridges(pairs, boot_record, wine_pid, max_width):
    if pairs is None:
        return []
    (name, _identity), anchor = clocks.parse(pairs.splitlines(), boot_record)
    if name.split("-")[2] != wine_pid:
        raise ValueError("clock evidence belongs to a different Wine process")
    result = []
    for left, right in zip(anchor, anchor[1:]):
        a, b = left["qpc_ns"], right["qpc_ns"]
        low = min(left["boottime"]["earliest_ns"] - a, right["boottime"]["earliest_ns"] - b)
        high = max(left["boottime"]["latest_ns"] - a, right["boottime"]["latest_ns"] - b)
        if b - a <= CLOCK_GAP_NS and high - low <= max_width:
            result.append((a, b, low, high))
    return result


def coverage(start, end, bridges):
    windows = []
    for a, b, offset_min, offset_max in bridges:
        left = max(a, start.latest_ns - offset_min)
        right = min(b, end.earliest_ns - offset_max)
        if right <= left:
            continue
        if windows and left <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(windows[-1][1], right))
        else:
            windows.append((left, right))
    return windows


def intervals(rows, windows, stall):
    totals = {k: {"duration_ns": 0, "gaps": 0, "maximum_measured_gap_ns": None, "longest_interval": None}
              for k in ("normal", "long_gap", "sequence_missing")}
    for left, right in zip(rows, rows[1:]):
        elapsed = right.timestamp_ns - left.timestamp_ns
        elapsed_in_phase = sum(max(0, min(b, right.timestamp_ns) - max(a, left.timestamp_ns)) for a, b in windows)
        if not elapsed_in_phase:
            continue
        kind = "sequence_missing" if right.sequence != left.sequence + 1 else "long_gap" if elapsed >= stall else "normal"
        summary = totals[kind]
        summary["duration_ns"] += elapsed_in_phase
        summary["gaps"] += 1
        if elapsed > (summary["maximum_measured_gap_ns"] or 0):
            summary["maximum_measured_gap_ns"] = elapsed
            summary["longest_interval"] = {"qpc_ns": [left.timestamp_ns, right.timestamp_ns],
                                           "sequence": [left.sequence, right.sequence],
                                           "phase_overlap_ns": elapsed_in_phase}
    return totals


def analyze(boot_record, name, data, *, scene=None, bounds=None, watch=None, pairs=None,
            world_end_ns=None, stall=SECOND, max_width=OFFSET_WIDTH_NS):
    run = stages.read_run(boot_record, boot.PICO)
    if run.process_created is None:
        raise ValueError("startup Present diagnostics require a verified process creation")
    if not 0 < stall <= fps.MAX_U64 or not 0 < max_width <= fps.MAX_U64:
        raise ValueError("expected positive stall threshold and offset uncertainty limits")
    wine_pid, digest = file_identity(name, data, boot_record, scene, bounds)
    # The vkd3d writer buffers rows. The last incomplete line cannot establish coverage.
    text = data.decode("ascii")
    partial = not text.endswith("\n")
    if partial:
        text = text[:text.rfind("\n") + 1]
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != fps.VKD3D_HEADER:
        raise ValueError("expected the vkd3d Present CSV header")
    rows, _ = fps.read_presents(lines)
    if rows[0].sequence == 0:
        raise ValueError("invalid initial Present sequence")
    explicit = bounds is not None and "stages" in bounds
    if explicit == (watch is not None):
        raise ValueError("provide either explicit startup stages or a same-run watch log")
    if world_end_ns is not None and explicit:
        raise ValueError("a last-running observation is used only with watch stage bounds")
    last_seen = None
    if world_end_ns is not None:
        last_seen = boot.read_bounds({"earliest_ns": world_end_ns, "latest_ns": world_end_ns}, "world end")
        if last_seen.earliest_ns <= run.process_created.latest_ns:
            raise ValueError("last-running observation must follow process creation")
    clock, phases = explicit_phases(bounds) if explicit else watch_phases(watch, run, last_seen)
    if last_seen is not None and "post_vfs4" not in phases:
        raise ValueError("last-running observation requires a bracketed fourth-group completion")
    if clock == QPC and scene is not None:
        menu = scene.get("start_ns")
        if (type(menu) is not int or not 0 < menu <= fps.MAX_U64
                or any(end.latest_ns > menu for _start, end in phases.values())):
            raise ValueError("direct QPC startup bounds reach beyond the captured scene start")
    if clock == BOOTTIME:
        for _name, (start, end) in phases.items():
            if (start.earliest_ns < run.process_created.earliest_ns or end.latest_ns <= start.earliest_ns
                    or (run.menu_ready is not None and end != run.menu_ready and end.latest_ns > run.menu_ready.earliest_ns)):
                raise ValueError("stage bounds conflict with verified process creation or menu observation")
    bridges = clock_bridges(pairs, boot_record, wine_pid, max_width)
    direct = clock == QPC
    if direct:
        bridges = [(rows[0].timestamp_ns, rows[-1].timestamp_ns, 0, 0)]
    reports = {}
    for phase in PHASES:
        if phase not in phases:
            reports[phase] = {"status": "missing_stage_bounds"}
            continue
        start, end = phases[phase]
        windows = [(max(a, rows[0].timestamp_ns), min(b, rows[-1].timestamp_ns))
                   for a, b in coverage(start, end, bridges) if b > rows[0].timestamp_ns and a < rows[-1].timestamp_ns]
        counts = intervals(rows, windows, stall) if windows else None
        duration = end.since(start)
        observed_ns = sum(b - a for a, b in windows)
        reports[phase] = {
            "status": "diagnostic" if counts is not None else "unverified_coverage",
            "start": {"earliest_ns": start.earliest_ns, "latest_ns": start.latest_ns},
            "end": {"earliest_ns": end.earliest_ns, "latest_ns": end.latest_ns},
            "stage_duration": boot.report_duration(duration),
            "covered_qpc_ranges_ns": windows,
            "covered_ns": observed_ns,
            "uncovered_at_least_ns": max(0, duration.earliest_ns - observed_ns),
            "intervals": counts,
        }
    return {
        "purpose": "startup_present_diagnostics",
        "present_file": name,
        "present_sha256": digest,
        "present_clock": QPC,
        "present_qpc_ns": [rows[0].timestamp_ns, rows[-1].timestamp_ns],
        "dropped_unterminated_row": partial,
        "start_sequence": rows[0].sequence,
        "end_sequence": rows[-1].sequence,
        "phase_clock": clock,
        "clock_alignment": "direct_qpc_marks" if direct else "bounded_pairs" if bridges else "unverified",
        "accepted_clock_pairs": len(bridges) if not direct else None,
        "long_gap_threshold_ns": stall,
        "phases": reports,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("present", type=Path)
    parser.add_argument("--scene", type=Path, help="captured same-process scene.json with the Present SHA-256")
    parser.add_argument("--bounds", type=Path, help="same-process Present identity and optional explicit stages JSON")
    parser.add_argument("--watch", type=Path, help="same-process watch-boot.sh log for VFS4 boundaries")
    parser.add_argument("--world-end-ns", type=int, help="verified BOOTTIME end before menu or last proven running instant")
    parser.add_argument("--clock-pairs", type=Path, help="saved same-process window_alloc_clock.py rounds")
    parser.add_argument("--stall-ms", type=int, default=1000)
    parser.add_argument("--max-offset-width-ms", type=int, default=1000)
    opts = parser.parse_args(argv)
    try:
        result = analyze(boot.load_json(opts.boot), opts.present.name, opts.present.read_bytes(),
                         scene=boot.load_json(opts.scene) if opts.scene else None,
                         bounds=boot.load_json(opts.bounds) if opts.bounds else None,
                         watch=opts.watch.read_text("ascii") if opts.watch else None,
                         pairs=opts.clock_pairs.read_text("ascii") if opts.clock_pairs else None,
                         world_end_ns=opts.world_end_ns, stall=opts.stall_ms * 1_000_000,
                         max_width=opts.max_offset_width_ms * 1_000_000)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0 if any(report["status"] == "diagnostic" for report in result["phases"].values()) else 2


if __name__ == "__main__":
    sys.exit(main())
