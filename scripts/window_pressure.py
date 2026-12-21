#!/usr/bin/env python3
"""Summarize Android pressure samples over a bounded interval, using local logs.

With --boot-record, --start and --end default to seconds after process creation.
With --basis uptime, they are seconds since device boot. The endpoints of a
sample or counter interval must lie wholly within the requested window. Rates
use elapsed time between the printed uptime readings. Counters are system-wide
and retain their original units. The optional watch log uses coarse process age
from wall time. Its rows provide approximate context for the monotonic samples.
"""

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys

if __package__:
    from .boot_compare import Bounds, PICO, read_bounds
else:
    from boot_compare import Bounds, PICO, read_bounds


SECOND = 1_000_000_000
UPTIME_STEP = 10_000_000
MAX_U64 = (1 << 64) - 1
COUNTERS = (
    "scan_direct", "steal_direct", "allocstall", "refault_file", "refault_anon",
    "majfault", "swapin", "swapout",
)
GAUGES = ("available_kib", "gfx_total_kib", "swapfree_kib")
WATCH_VALUES = ("avail_MiB", "game_anon_MiB", "game_swap_MiB", "steam_anon_MiB")


def seconds_ns(raw):
    match = re.fullmatch(r"([0-9]{1,20})(?:\.([0-9]{1,9}))?", raw)
    if not match:
        raise ValueError(f"expected unsigned decimal seconds, got {raw!r}")
    result = int(match[1]) * SECOND + int((match[2] or "").ljust(9, "0"))
    if result > MAX_U64:
        raise ValueError("time exceeds the nanosecond clock range")
    return result


def read_creation(text):
    item = json.loads(text)
    if (not isinstance(item, dict) or type(item.get("schema_version")) is not int
            or item["schema_version"] != 1 or item.get("platform") != PICO
            or item.get("clock") != "CLOCK_BOOTTIME"):
        raise ValueError("expected a version 1 PICO CLOCK_BOOTTIME boot record")
    if type(item.get("pid")) is not int or not 0 < item["pid"] <= MAX_U64:
        raise ValueError("expected a positive game PID in the boot record")
    return read_bounds(item.get("process_created"), "process_created")


def table(text, required):
    """Read complete rows. A writer may still be appending the final row."""
    lines = text.splitlines()
    if not lines:
        raise ValueError("empty log")
    header = lines[0].split()
    if not set(required) <= set(header) or len(set(header)) != len(header):
        raise ValueError(f"unexpected log header, expected columns {', '.join(required)}")
    dropped_tail = len(lines) > 1 and not text.endswith("\n")
    rows = []
    for number, line in enumerate(lines[1:-1] if dropped_tail else lines[1:], 2):
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != len(header):
            raise ValueError(f"line {number}: expected {len(header)} columns, got {len(fields)}")
        rows.append(dict(zip(header, fields)))
    return rows, dropped_tail


def value(row, name):
    raw = row.get(name, "-")
    if raw == "-":
        return None
    if not re.fullmatch(r"[0-9]{1,20}", raw) or int(raw) > MAX_U64:
        raise ValueError(f"invalid {name} value {raw!r}")
    return int(raw)


@dataclass(frozen=True)
class Sample:
    uptime_ns: int
    values: dict

    def uptime(self):
        return Bounds(self.uptime_ns, self.uptime_ns + UPTIME_STEP - 1)

    def age(self, created):
        uptime = self.uptime()
        # Keep negative bounds so pre-launch pressure rows cannot be mistaken for age zero.
        return Bounds(uptime.earliest_ns - created.latest_ns, uptime.latest_ns - created.earliest_ns)

    def endpoint(self, created, metric=None):
        result = {"uptime_s": self.uptime_ns / SECOND}
        if created:
            age = self.age(created)
            result["age_s"] = [age.earliest_ns / SECOND, age.latest_ns / SECOND]
        if metric:
            result["value"] = self.values[metric]
        return result


def read_pressure(text):
    rows, dropped_tail = table(text, ("uptime_s",))
    samples = []
    for row in rows:
        raw = row["uptime_s"]
        if not re.fullmatch(r"[0-9]+\.[0-9]{2}", raw):
            raise ValueError(f"invalid /proc/uptime sample {raw!r}")
        stamp = seconds_ns(raw)
        if stamp + UPTIME_STEP - 1 > MAX_U64 or (samples and stamp <= samples[-1].uptime_ns):
            raise ValueError("pressure uptime must be in range and strictly increasing")
        samples.append(Sample(stamp, {name: value(row, name) for name in COUNTERS + GAUGES}))
    if not samples:
        raise ValueError("no complete pressure samples")
    return samples, dropped_tail


def interval(left, right, created, metric=None):
    result = {
        "start": left.endpoint(created, metric),
        "end": right.endpoint(created, metric),
        "sample_span_s": (right.uptime_ns - left.uptime_ns) / SECOND,
    }
    if metric:
        result["delta"] = right.values[metric] - left.values[metric]
        result["per_second"] = result["delta"] / result["sample_span_s"]
    return result


def summarize_metric(name, samples, pairs, created, max_gap):
    gauge = name in GAUGES
    valid = []
    skipped = {"gap": 0, "missing": 0}
    if not gauge:
        skipped["reset"] = 0
    for left, right in pairs:
        first, last = left.values[name], right.values[name]
        if right.uptime_ns - left.uptime_ns > max_gap:
            skipped["gap"] += 1
        elif first is None or last is None:
            skipped["missing"] += 1
        elif not gauge and last < first:
            skipped["reset"] += 1
        else:
            valid.append(interval(left, right, created, name))
    points = [sample for sample in samples if sample.values[name] is not None]
    result = {
        "first": points[0].endpoint(created, name) if points else None,
        "last": points[-1].endpoint(created, name) if points else None,
        "samples": len(points),
        "valid_intervals": len(valid),
        "valid_span_s": round(sum(item["sample_span_s"] for item in valid), 2),
        "skipped_intervals": skipped,
    }
    fastest = max(valid, key=lambda item: item["per_second"], default=None)
    if not gauge:
        result["observed_delta"] = sum(item["delta"] for item in valid) if valid else None
        result["peak_rate"] = fastest
        return result

    highest = max(points, key=lambda sample: sample.values[name], default=None)
    lowest = min(points, key=lambda sample: sample.values[name], default=None)
    slowest = min(valid, key=lambda item: item["per_second"], default=None)
    result.update({
        "min": lowest.endpoint(created, name) if lowest else None,
        "max": highest.endpoint(created, name) if highest else None,
        "fastest_rise": fastest if fastest and fastest["delta"] > 0 else None,
        "fastest_drop": slowest if slowest and slowest["delta"] < 0 else None,
    })
    return result


def summarize_pressure(samples, created, basis, start, end, max_gap):
    def clock(sample):
        return sample.age(created) if basis == "age" else sample.uptime()

    actual_start = clock(samples[0]).earliest_ns
    actual_end = clock(samples[-1]).latest_ns
    lower = actual_start if start is None else start
    upper = actual_end if end is None else end
    if start is not None and end is not None and end <= start:
        raise ValueError("--end must be greater than --start")
    selected = [sample for sample in samples
                if lower <= clock(sample).earliest_ns and clock(sample).latest_ns <= upper]
    pairs = list(zip(selected, selected[1:]))
    first, last = (selected[0], selected[-1]) if selected else (None, None)
    return {
        "basis": basis,
        "requested_s": [start / SECOND if start is not None else None,
                        end / SECOND if end is not None else None],
        "log_first": samples[0].endpoint(created),
        "log_last": samples[-1].endpoint(created),
        "first": first.endpoint(created) if first else None,
        "last": last.endpoint(created) if last else None,
        "selected_samples": len(selected),
        "span_s": (last.uptime_ns - first.uptime_ns) / SECOND if first else None,
        "max_gap_s": max_gap / SECOND,
        "gaps": [interval(left, right, created) for left, right in pairs
                 if right.uptime_ns - left.uptime_ns > max_gap],
        "metrics": {name: summarize_metric(name, selected, pairs, created, max_gap)
                    for name in COUNTERS + GAUGES},
    }


def read_watch(text):
    rows, dropped_tail = table(text, ("time", "age_s"))
    points = []
    for row in rows:
        age = value(row, "age_s")
        if age is None or (points and age <= points[-1]["age_s"]):
            raise ValueError("watch ages must be present and strictly increasing")
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]", row["time"]):
            raise ValueError("invalid watch wall time")
        points.append({"time": row["time"], "age_s": age,
                       **{name: value(row, name) for name in WATCH_VALUES}})
    return points, dropped_tail


def watch_context(points, report):
    def bracket(endpoint):
        if not endpoint:
            return None
        earliest, latest = endpoint["age_s"]
        return {
            "at_or_before": next((p for p in reversed(points) if p["age_s"] <= earliest), None),
            "at_or_after": next((p for p in points if p["age_s"] >= latest), None),
        }

    first, last = report["first"], report["last"]
    return {
        "basis": "coarse wall-derived process age; approximate alignment",
        "log_first": points[0] if points else None,
        "log_last": points[-1] if points else None,
        "pressure_log_start": bracket(report["log_first"]),
        "selected_start": bracket(first),
        "selected_end": bracket(last),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pressure", type=Path, help="watch-window-pressure.sh log")
    parser.add_argument("--boot-record", type=Path, help="same-run PICO startup JSON")
    parser.add_argument("--watch", type=Path, help="same-run watch-boot.sh log")
    parser.add_argument("--basis", choices=("uptime", "age"))
    parser.add_argument("--start", help="earliest included seconds in the selected basis")
    parser.add_argument("--end", help="latest included seconds in the selected basis")
    parser.add_argument("--max-gap", default="2.5", help="maximum valid sample spacing in seconds (default: 2.5)")
    opts = parser.parse_args(argv)
    basis = opts.basis or ("age" if opts.boot_record else "uptime")
    if (basis == "age" or opts.watch) and not opts.boot_record:
        parser.error("age alignment and --watch require --boot-record")
    try:
        start = seconds_ns(opts.start) if opts.start is not None else None
        end = seconds_ns(opts.end) if opts.end is not None else None
        gap = seconds_ns(opts.max_gap)
        if not gap:
            raise ValueError("--max-gap must be positive")
        created = read_creation(opts.boot_record.read_text()) if opts.boot_record else None
        samples, dropped_tail = read_pressure(opts.pressure.read_text())
        if created and samples[-1].uptime().latest_ns < created.earliest_ns:
            raise ValueError("pressure log ends before the recorded process creation")
        report = summarize_pressure(samples, created, basis, start, end, gap)
        report["ignored_unterminated_pressure_row"] = dropped_tail
        if created:
            report["process_created"] = asdict(created)
        if opts.watch:
            watch, dropped_tail = read_watch(opts.watch.read_text())
            report["watch"] = watch_context(watch, report)
            report["watch"]["ignored_unterminated_row"] = dropped_tail
        print(json.dumps(report, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(f"window_pressure: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
