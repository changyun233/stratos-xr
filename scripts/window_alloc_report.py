#!/usr/bin/env python3
"""Report vkd3d allocation snapshots and optionally align local PICO pressure logs."""

import argparse
import csv
from dataclasses import asdict, dataclass
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
import runpy

if __package__:
    from . import boot_compare as boot, window_budget as budget, window_pressure as pressure
else:
    import boot_compare as boot
    import window_budget as budget
    import window_pressure as pressure


ALLOC_NAME = re.compile(r"window-alloc-[1-9][0-9]{0,9}-[1-9][0-9]{0,9}-(?:0|[1-9][0-9]{0,19})\.csv")
QPC = "wine-qpc-ns"
BOOTTIME = "CLOCK_BOOTTIME"
SECOND = pressure.SECOND
CHECKER = runpy.run_path(str(Path(__file__).with_name("check-window-alloc-stats.py")))
KINDS = CHECKER["KINDS"]
KIND_FIELDS = CHECKER["KIND_FIELDS"]


@dataclass(frozen=True)
class CsvSnapshot:
    text: str

    # The existing validator only uses this part of its path argument.
    def open(self, *, encoding, newline):
        return StringIO(self.text, newline=newline)


def allocation_rows(text):
    dropped_tail = bool(text and not text.endswith("\n"))
    if dropped_tail:
        text = text[:text.rfind("\n") + 1]
    CHECKER["check"](CsvSnapshot(text))
    rows = [{key: int(value) for key, value in row.items()} for row in csv.DictReader(StringIO(text))]
    return rows, dropped_tail


def first_report(rows, key, target, max_gap):
    for i, row in enumerate(rows):
        if row[key] == target:
            before = rows[i - 1]["timestamp_ns"] if i else None
            after = row["timestamp_ns"]
            return {
                "first_sample": row["sample"], "qpc_bounds_ns": [before, after],
                "after_sampling_gap": before is not None and after - before > max_gap,
                "value": target,
            }
    return None


def allocation_summary(rows, max_gap, dropped_tail):
    first, last = rows[0], rows[-1]
    runs, gaps = [], []
    start = first["timestamp_ns"]
    for left, right in zip(rows, rows[1:]):
        a, b = left["timestamp_ns"], right["timestamp_ns"]
        if b - a > max_gap:
            if a > start:
                runs.append((start, a))
            gaps.append({"qpc_bounds_ns": [a, b], "span_ns": b - a,
                         "allocations_recorded": sum(right[f"{kind}_allocs"] - left[f"{kind}_allocs"] for kind in KINDS),
                         "peak_increased": right["peak_B"] > left["peak_B"]})
            start = b
    if last["timestamp_ns"] > start:
        runs.append((start, last["timestamp_ns"]))

    peaks = {"total_peak": first_report(rows, "peak_B", last["peak_B"], max_gap) if last["peak_B"] else None}
    for kind in KINDS:
        key = f"{kind}_peak_B"
        peaks[f"{kind}_peak"] = first_report(rows, key, last[key], max_gap) if last[key] else None
    peaks["pace_exhaustion"] = first_report(rows, "pace_exhausted", 1, max_gap)
    if stamp := last["pace_last_finish_ns"]:
        event = first_report(rows, "pace_last_finish_ns", stamp, max_gap)
        event.update(qpc_bounds_ns=[stamp, stamp], after_sampling_gap=False)
        peaks["last_pace_finish"] = event
    return {
        "clock": QPC, "samples": len(rows), "qpc_bounds_ns": [first["timestamp_ns"], last["timestamp_ns"]],
        "teardown_observed": bool(last["final"]), "dropped_unterminated_row": dropped_tail,
        "sampled_live_max_B": max(row["live_B"] for row in rows),
        "live_B": last["live_B"], "peak_B": last["peak_B"], "unmatched_frees": last["unmatched_frees"],
        "by_kind": {kind: {field: last[f"{kind}_{field}"] for field in KIND_FIELDS} for kind in KINDS},
        "pacing": {field: value for field, value in last.items() if field.startswith("pace_")},
        "events": peaks, "sampling_gaps": gaps, "continuous_qpc_ranges_ns": runs,
    }


@dataclass(frozen=True)
class Bridge:
    first_qpc_ns: int
    last_qpc_ns: int
    min_offset_ns: int
    max_offset_ns: int
    rejection_reason: str | None = None


def bridges_from_evidence(record, alloc_file, alloc_text, pressure_text, boot_record, created, max_gap, max_width):
    if (not isinstance(record, dict) or type(record.get("schema_version")) is not int or record["schema_version"] != 1
            or record.get("alloc_clock") != QPC or record.get("pressure_clock") != BOOTTIME):
        raise ValueError("expected clock-anchor schema 1 for Wine QPC and CLOCK_BOOTTIME")
    if (type(record.get("pid")) is not int or record["pid"] != boot_record["pid"]
            or type(record.get("start_ticks")) is not int or record["start_ticks"] <= 0
            or record["start_ticks"] != boot_record.get("start_ticks") or record.get("alloc_file") != alloc_file):
        raise ValueError("clock anchors do not identify this launch and allocation stream")
    if (record.get("alloc_sha256") != sha256(alloc_text.encode("ascii")).hexdigest()
            or record.get("pressure_sha256") != sha256(pressure_text.encode("ascii")).hexdigest()):
        raise ValueError("clock anchors do not bind both input snapshots")
    anchors = record.get("anchors")
    if not isinstance(anchors, list) or len(anchors) < 2:
        raise ValueError("at least two independent clock anchors are required")

    previous_qpc, previous_bounds = None, None
    result = []
    for anchor in anchors:
        qpc = anchor.get("qpc_ns") if isinstance(anchor, dict) else None
        if type(qpc) is not int or not 0 <= qpc <= pressure.MAX_U64:
            raise ValueError("invalid clock-anchor QPC timestamp")
        bounds = boot.read_bounds(anchor.get("boottime"), "clock-anchor BOOTTIME")
        if bounds.earliest_ns < created.latest_ns:
            raise ValueError("clock anchors must follow this game process creation")
        if previous_qpc is not None:
            if qpc <= previous_qpc or bounds.earliest_ns <= previous_bounds.latest_ns:
                raise ValueError("QPC and BOOTTIME anchor brackets must be ordered and disjoint")
            lo = min(previous_bounds.earliest_ns - previous_qpc, bounds.earliest_ns - qpc)
            hi = max(previous_bounds.latest_ns - previous_qpc, bounds.latest_ns - qpc)
            reason = None
            if qpc - previous_qpc > max_gap:
                reason = "clock-anchor gap exceeds the configured limit"
            elif hi - lo > max_width:
                reason = "clock offset uncertainty or change exceeds the configured limit"
            result.append(Bridge(previous_qpc, qpc, lo, hi, reason))
        previous_qpc, previous_bounds = qpc, bounds
    return result


def event_offset(bridges, start, end, max_width):
    # An event may cross several successive anchor pairs. Require coverage of
    # the whole bracket and keep their combined conservative offset envelope.
    selected = [b for b in bridges if b.last_qpc_ns > start and b.first_qpc_ns < end]
    if start == end:
        selected = [b for b in bridges if b.first_qpc_ns <= start <= b.last_qpc_ns and not b.rejection_reason]
    if (not selected or selected[0].first_qpc_ns > start or selected[-1].last_qpc_ns < end
            or any(b.rejection_reason for b in selected)):
        return None
    lo = min(b.min_offset_ns for b in selected)
    hi = max(b.max_offset_ns for b in selected)
    return (lo, hi) if hi - lo <= max_width else None


def paired_report(allocation, rows, samples, created, bridges, max_width, pressure_gap):
    windows = []
    for bridge in bridges:
        if bridge.rejection_reason:
            continue
        for start, end in allocation["continuous_qpc_ranges_ns"]:
            qpc_start = max(start, bridge.first_qpc_ns)
            qpc_end = min(end, bridge.last_qpc_ns)
            # Keep only pressure observations known to be within BOTH bounds
            # even at either extreme of the accepted offset envelope.
            low = qpc_start + bridge.max_offset_ns
            high = qpc_end + bridge.min_offset_ns
            if high <= low:
                continue
            observed = [row for row in rows if qpc_start <= row["timestamp_ns"] <= qpc_end]
            if not observed:
                continue
            system = pressure.summarize_pressure(samples, created, "uptime", low, high, pressure_gap)
            windows.append({
                "qpc_bounds_ns": [qpc_start, qpc_end], "guaranteed_boottime_bounds_ns": [low, high],
                "allocation_samples": len(observed),
                "allocation_observed_qpc_bounds_ns": [observed[0]["timestamp_ns"], observed[-1]["timestamp_ns"]],
                "sampled_live_max_B": max(row["live_B"] for row in observed),
                "running_peak_B_at_last_sample": observed[-1]["peak_B"], "pressure": system,
            })

    events = {}
    for key, event in allocation["events"].items():
        if event is None:
            continue
        start, end = event["qpc_bounds_ns"]
        if start is None:
            events[key] = {"rejection_reason": "event already recorded at the first allocation snapshot"}
            continue
        offset = event_offset(bridges, start, end, max_width)
        if offset is None:
            events[key] = {"rejection_reason": "event is not fully bounded by reliable clock anchors"}
            continue
        low, high = start + offset[0], end + offset[1]
        age = [low - created.latest_ns, high - created.earliest_ns]
        result = {"possible_boottime_bounds_ns": [low, high], "possible_process_age_ns": age}
        if event["after_sampling_gap"]:
            result["rejection_reason"] = "allocation event time is unresolved across a sampling gap"
        else:
            before = next((s for s in reversed(samples)
                           if low - pressure_gap <= s.uptime().latest_ns <= low), None)
            after = next((s for s in samples if high <= s.uptime_ns <= high + pressure_gap), None)
            for label, sample in (("pressure_before", before), ("pressure_after", after)):
                result[label] = ({**sample.endpoint(created), "gauges_kib": {k: sample.values[k] for k in pressure.GAUGES}}
                                 if sample is not None else None)
            if before is None or after is None:
                result["rejection_reason"] = "system pressure lacks nearby samples on both sides of this event"
        events[key] = result

    aligned = any(w["pressure"]["selected_samples"] for w in windows)
    return {"status": "aligned" if aligned else "unverified",
            "rejection_reason": None if aligned else "no pressure samples within reliably aligned allocation intervals",
            "bridge_intervals": [asdict(bridge) for bridge in bridges], "windows": windows, "events": events}


def analyze(alloc_path, pressure_path, boot_path, anchor_path=None, *, alloc_gap=2_500_000_000,
            pressure_gap=2_500_000_000, anchor_gap=120 * SECOND, max_width=100_000_000):
    if not ALLOC_NAME.fullmatch(alloc_path.name):
        raise ValueError("expected the original window-alloc Wine PID/device/tick filename")
    alloc_text = budget.snapshot(alloc_path, allow_append=True)
    pressure_text = budget.snapshot(pressure_path, allow_append=True)
    boot_record = boot.load_json(boot_path)
    created = pressure.read_creation(json.dumps(boot_record))
    rows, alloc_tail = allocation_rows(alloc_text)
    pressure.table(pressure_text, ("uptime_s", *pressure.COUNTERS, *pressure.GAUGES))
    samples, pressure_tail = pressure.read_pressure(pressure_text)
    allocation = allocation_summary(rows, alloc_gap, alloc_tail)
    system = pressure.summarize_pressure(samples, created, "age", 0, None, pressure_gap)
    alignment = {"status": "unverified", "rejection_reason": "missing same-run Wine QPC/BOOTTIME anchors"}
    if anchor_path is not None:
        try:
            anchors = boot.load_json(anchor_path)
        except (ValueError, OSError):
            alignment = {"status": "unverified", "rejection_reason": "invalid or unreadable clock-anchor JSON"}
        else:
            try:
                bridges = bridges_from_evidence(anchors, alloc_path.name, alloc_text, pressure_text,
                                                boot_record, created, anchor_gap, max_width)
            except ValueError as exc:
                alignment = {"status": "unverified", "rejection_reason": str(exc)}
            else:
                alignment = paired_report(allocation, rows, samples, created, bridges, max_width, pressure_gap)
    return {
        "allocation": allocation,
        "pressure": {"clock": BOOTTIME, "dropped_unterminated_row": pressure_tail, "summary": system},
        "alignment": alignment,
        "notes": [
            "Allocation sizes account for explicit Vulkan allocations and declared imports, not resident physical memory.",
            "Cumulative peak and exhaustion first observed between two snapshots have no exact event timestamp.",
            "Requested pacing milliseconds may overlap; exhaustion does not identify which budget was exhausted.",
            "Clock alignment is local to accepted anchor intervals and assumes no unobserved clock jump inside each interval.",
            "System pressure is device-wide. No pressure counters are interpolated across long gaps.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("allocation_csv", type=Path, help="original numeric window-alloc-*.csv export")
    parser.add_argument("pressure_log", type=Path, help="numeric watch-window-pressure.sh export")
    parser.add_argument("boot_record", type=Path, help="matching PICO process creation JSON")
    parser.add_argument("--clock-anchors", type=Path, help="same-run QPC/BOOTTIME anchor JSON")
    for option, default in (("alloc-gap", "2.5"), ("pressure-gap", "2.5"),
                            ("anchor-gap", "120"), ("max-offset-width", "0.1")):
        parser.add_argument(f"--{option}", default=default, metavar="SECONDS")
    args = parser.parse_args(argv)
    try:
        options = {name: pressure.seconds_ns(getattr(args, name))
                   for name in ("alloc_gap", "pressure_gap", "anchor_gap", "max_offset_width")}
        if any(value <= 0 for value in options.values()):
            raise ValueError("gap and uncertainty limits must be positive")
        options["max_width"] = options.pop("max_offset_width")
        report = analyze(args.allocation_csv, args.pressure_log, args.boot_record, args.clock_anchors, **options)
    except (UnicodeError, OSError, csv.Error):
        parser.error("unable to read one of the numeric input files")
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["alignment"]["status"] == "aligned" else 2


if __name__ == "__main__":
    raise SystemExit(main())
