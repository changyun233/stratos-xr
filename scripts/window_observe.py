#!/usr/bin/env python3
"""Analyze one numeric WxrPresentStats v1 session on Android System.nanoTime."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re

if __package__:
    from .window_budget import snapshot
else:
    from window_budget import snapshot


SECOND = 1_000_000_000
REPORT_PERIOD_NS = 2 * SECOND
DEFAULT_GAP_NS = 3 * SECOND
LONG_MAX = (1 << 63) - 1
INT_MAX = (1 << 31) - 1
SHORT_MAX = (1 << 15) - 1
REASONS = ("offset", "width", "height", "source_not_gpu", "target_not_gpu", "pitch_only")
FENCES = ("no_sync", "none", "unknown", "ready", "after_poll", "timeout", "interrupted")
STRIDES = ("source", "target")
PRESENT_KEYS = ("flip", "copy", *(f"copy_{key}" for key in REASONS))
FENCE_KEYS = tuple(f"fence_{key}" for key in FENCES)
GL_KEYS = ("gl_callbacks", "gl_draws", "gl_uploads", "gl_callback_ns")
COUNT_KEYS = (*PRESENT_KEYS, *FENCE_KEYS, "fence_ns", "copy_ns", *GL_KEYS)
FIELDS = (
    "version", "started_ns", *PRESENT_KEYS,
    *(f"{key}_stride_{edge}" for key in STRIDES for edge in ("min", "max")),
    *FENCE_KEYS, "fence_ns", "fence_max_ns", "copy_ns", "copy_max_ns", *GL_KEYS, "snapshot_ns",
)
ROW = re.compile(r"1(?:,(?:0|[1-9][0-9]{0,18})){29}")
NUMBER = re.compile(r"(?:0|[1-9][0-9]{0,18})")


@dataclass(frozen=True)
class Sample:
    values: dict

    @property
    def start(self):
        return self.values["started_ns"]

    @property
    def end(self):
        return self.start + self.values["snapshot_ns"]

    def stride(self, name):
        return [self.values[f"{name}_stride_{edge}"] or None for edge in ("min", "max")]


@dataclass(frozen=True)
class Interval:
    before: Sample
    after: Sample
    counts: dict

    @property
    def nominal(self):
        return self.after.start - self.before.start

    @property
    def duration(self):
        return [self.after.start - self.before.end, self.after.end - self.before.start]

    @property
    def exposure(self):
        return [self.before.start, self.after.end]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def presents(counts):
    return counts["flip"] + counts["copy"]


def measured_fences(counts):
    return presents(counts) - counts["fence_no_sync"]


def validate_counts(counts):
    number = presents(counts)
    require(number <= LONG_MAX, "combined Present count exceeds the signed 64-bit range")
    require(number == sum(counts[f"fence_{key}"] for key in FENCES), "inconsistent Present and fence counts")
    copy, pitch = counts["copy"], counts["copy_pitch_only"]
    require(all(counts[f"copy_{key}"] <= copy for key in REASONS)
            and sum(counts[f"copy_{key}"] for key in REASONS[:-1]) >= copy
            and pitch <= counts["copy_width"]
            and all(pitch + counts[f"copy_{key}"] <= copy for key in REASONS if key not in ("width", "pitch_only")),
            "inconsistent COPY reasons")
    callbacks, draws, uploads = (counts[key] for key in ("gl_callbacks", "gl_draws", "gl_uploads"))
    require(callbacks <= draws <= callbacks * INT_MAX and uploads <= draws, "inconsistent GL callback counts")
    require(callbacks or not counts["gl_callback_ns"], "GL callback time without callbacks")


def validate_timing(counts, sample, previous=None):
    for name, n in (("fence", measured_fences(counts)), ("copy", counts["copy"])):
        maximum = sample.values[f"{name}_max_ns"]
        total = counts[f"{name}_ns"]
        prior_max = previous.values[f"{name}_max_ns"] if previous else 0
        require(maximum >= prior_max and total <= n * maximum
                and (maximum == prior_max or total >= maximum),
                f"inconsistent {name} time, event count or cumulative maximum")


def read(data):
    require(bool(data) and data.endswith("\n"), "empty input or incomplete final CSV row")
    result = []
    for index, line in enumerate(data[:-1].split("\n"), 1):
        try:
            require(ROW.fullmatch(line.removesuffix("\r")) is not None, "expected exactly 30 decimal v1 columns")
            values = dict(zip(FIELDS, map(int, line.split(",")), strict=True))
            require(all(value <= LONG_MAX for value in values.values()), "signed 64-bit overflow")
            follow = Sample(values)
            require(follow.start > 0 and follow.end <= LONG_MAX, "invalid snapshot time or end overflow")
            validate_counts(values)
            validate_timing(values, follow)
            for name in STRIDES:
                lo, hi = values[f"{name}_stride_min"], values[f"{name}_stride_max"]
                require((lo == hi == 0) or (presents(values) and 0 < lo <= hi <= SHORT_MAX),
                        f"invalid cumulative {name} stride")
            require(not values["copy_pitch_only"] or values["source_stride_max"] > 1920,
                    "pitch-only count without an observed padded source stride")
            if result:
                make_interval(result[-1], follow)
        except ValueError as exc:
            raise ValueError(f"row {index}: {exc}") from None
        result.append(follow)
    require(len(result) >= 2, "at least two complete snapshots are required")
    return result


def make_interval(before, after):
    require(after.start >= before.end + REPORT_PERIOD_NS, "snapshot clock backjump, overlap or interleaved reporter")
    difference = {key: after.values[key] - before.values[key] for key in COUNT_KEYS}
    require(all(n >= 0 for n in difference.values()), "counter reset, overflow or merged session")
    validate_counts(difference)
    validate_timing(difference, after, before)
    n = presents(difference)
    for name in STRIDES:
        a, b = before.stride(name)
        c, d = after.stride(name)
        if a is not None:
            require(c is not None and c <= a and d >= b, f"{name} stride extrema reset or contracted")
        new_values = {value for value, old in ((c, a), (d, b)) if value != old}
        require(len(new_values) <= n, f"{name} stride extrema changed without enough Present requests")
    return Interval(before, after, difference)


def average(total, n):
    return total / n if n else None


def percentile(values, percent):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[(len(ordered) * percent + 99) // 100 - 1]


def local_max_bounds(item, key, n):
    if not n:
        return None
    total = item.counts[f"{key}_ns"]
    previous = item.before.values[f"{key}_max_ns"]
    cum = item.after.values[f"{key}_max_ns"]
    return [cum, cum] if cum > previous else [(total + n - 1) // n, min(total, cum)]


def count_summary(intervals):
    counts = {key: sum(item.counts[key] for item in intervals) for key in COUNT_KEYS}
    fence_samples, present_samples = measured_fences(counts), presents(counts)
    timings = {
        "fence_including_checks": {
            "samples": fence_samples, "total_ns": counts["fence_ns"],
            "mean_ns_per_check_or_wait": average(counts["fence_ns"], fence_samples),
            "mean_ns_per_present_request": average(counts["fence_ns"], present_samples),
        },
        "copy_area": {"samples": counts["copy"], "total_ns": counts["copy_ns"],
                      "mean_ns_per_copy": average(counts["copy_ns"], counts["copy"])},
        "java_gl_callback": {"samples": counts["gl_callbacks"], "total_ns": counts["gl_callback_ns"],
                             "mean_ns_per_callback": average(counts["gl_callback_ns"], counts["gl_callbacks"])},
    }
    for key, output, sample_count in (
        ("fence", "fence_including_checks", measured_fences), ("copy", "copy_area", lambda row: row["copy"]),
    ):
        bounds = [local_max_bounds(item, key, sample_count(item.counts)) for item in intervals]
        measured = [bound for bound in bounds if bound is not None]
        timings[output]["local_max_ns_bounds"] = [max(bound[j] for bound in measured) for j in (0, 1)] if measured else None
    return {
        "present_requests": present_samples, "flip": counts["flip"], "copy": counts["copy"],
        "copy_reasons": {key: counts[f"copy_{key}"] for key in REASONS},
        "fences": {key: counts[f"fence_{key}"] for key in FENCES},
        "gl_callbacks_with_target_draw": counts["gl_callbacks"], "gl_target_draws": counts["gl_draws"],
        "gl_cpu_buffer_uploads": counts["gl_uploads"], "timing": timings,
    }


def stride_summary(intervals):
    result = {}
    for name in STRIDES:
        changes = []
        for item in intervals:
            previous = item.before.stride(name)
            current = item.after.stride(name)
            if current != previous:
                changes.append({"observation_envelope_ns": item.exposure, "cumulative_positive_stride_px": current})
        result[name] = {
            "last_selected_cumulative_positive_range_px": intervals[-1].after.stride(name) if intervals else None,
            "cumulative_extrema_updates": changes,
        }
    return result


def exposure_bounds(intervals):
    # Adjacent intervals share one snapshot and its timing uncertainty cancels within each lane.
    runs = []
    for item in intervals:
        if runs and item.before is runs[-1][1]:
            runs[-1] = (runs[-1][0], item.after)
        else:
            runs.append((item.before, item.after))
    return {
        "envelopes_ns": [[a.start, b.end] for a, b in runs],
        "duration_ns_bounds": [sum(b.start - a.end for a, b in runs), sum(b.end - a.start for a, b in runs)],
    }


def within(sample, lo, hi):
    return lo <= sample.start <= sample.end <= hi


def analyze(rows, *, start_ns=None, end_ns=None, max_gap_ns=DEFAULT_GAP_NS):
    lo = rows[0].start if start_ns is None else start_ns
    hi = rows[-1].end if end_ns is None else end_ns
    require(0 <= lo < hi <= LONG_MAX, "invalid observation window")
    require(REPORT_PERIOD_NS <= max_gap_ns <= LONG_MAX, "gap threshold must be at least the two-second report period")
    pairs = [make_interval(a, b) for a, b in zip(rows, rows[1:])]
    selected = [p for p in pairs if lo <= p.exposure[0] and p.exposure[1] <= hi]
    continuous = [p for p in selected if p.nominal <= max_gap_ns]
    gaps = [p for p in selected if p.nominal > max_gap_ns]
    snapshots = [r.values["snapshot_ns"] for r in rows if within(r, lo, hi)]
    bounds = exposure_bounds(continuous)
    summary = count_summary(continuous)
    nominal = sum(p.nominal for p in continuous)
    duration_lo, duration_hi = bounds["duration_ns_bounds"]
    summary["present_requests_per_second"] = {
        "nominal": summary["present_requests"] * SECOND / nominal,
        "bounds": [summary["present_requests"] * SECOND / duration_hi, summary["present_requests"] * SECOND / duration_lo],
    } if continuous else None
    return {
        "clock": "Android System.nanoTime",
        "scope": "one XServer session, 1920x1080 target drawables",
        "capture_snapshot_count": len(rows),
        "capture_envelope_ns": [rows[0].start, rows[-1].end],
        "requested_ns": [lo, hi],
        "complete_intervals": len(selected),
        "continuous_intervals": len(continuous),
        "active_present_intervals": sum(bool(presents(p.counts)) for p in continuous),
        "limited_interval_evidence": len(continuous) <= 2,
        "reporting_gap_threshold_ns": max_gap_ns,
        "gaps_in_capture": sum(p.nominal > max_gap_ns for p in pairs),
        "skipped_boundary_intervals": sum(lo < p.exposure[1] and p.exposure[0] < hi for p in pairs) - len(selected),
        "edges_outside_capture_ns": [max(0, min(hi, rows[0].start) - lo), max(0, hi - max(lo, rows[-1].end))],
        "continuous_exposure": bounds | {"nominal_duration_ns": nominal},
        "continuous_totals": summary,
        "stride": stride_summary(continuous),
        "snapshot_prepare_ns": {
            "samples": len(snapshots), "mean": average(sum(snapshots), len(snapshots)),
            "p50": percentile(snapshots, 50), "p95": percentile(snapshots, 95),
            "min": min(snapshots, default=None), "max": max(snapshots, default=None),
        },
        "intervals": [
            {"observation_envelope_ns": p.exposure, "duration_ns_bounds": p.duration,
             "nominal_duration_ns": p.nominal, "reporting_gap": p.nominal > max_gap_ns, **count_summary([p])}
            for p in selected
        ],
        "reporting_gaps": [
            {"observation_envelope_ns": p.exposure, "nominal_duration_ns": p.nominal,
             "present_request_delta": presents(p.counts), "gl_callback_delta": p.counts["gl_callbacks"]}
            for p in gaps
        ],
        "notes": [
            "Export one known XServer session. Version 1 carries no session or PID to authenticate provenance.",
            "First-snapshot cumulative activity predates the first available difference.",
            "The two lane readings are coherent individually, within each snapshot preparation envelope.",
            "Reporting gaps can be missed snapshots or reporter scheduling delay; their deltas stay out of continuous rates.",
            "Fence totals include nonblocking checks. COPY is copyArea elapsed; notification time and render-lock wait are outside it.",
            "GL covers the Java callback, including submission. GPU execution, EGL swap and SurfaceFlinger are outside that scope.",
            "Snapshot preparation excludes log output. Wine QPC and game FPS are separate measurements.",
            "Stride extrema only describe positive strides since session start; COPY reasons can overlap.",
        ],
    }


def ns(value):
    if NUMBER.fullmatch(value) is None or int(value) > LONG_MAX:
        raise argparse.ArgumentTypeError("expected nonnegative signed 64-bit nanoseconds")
    return int(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="headerless numeric CSV from one XServer session")
    parser.add_argument("--start-ns", type=ns)
    parser.add_argument("--end-ns", type=ns)
    parser.add_argument("--max-gap-ns", type=ns, default=DEFAULT_GAP_NS)
    args = parser.parse_args(argv)
    try:
        rows = read(snapshot(args.capture, allow_append=True))
        result = analyze(rows, start_ns=args.start_ns, end_ns=args.end_ns, max_gap_ns=args.max_gap_ns)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["continuous_intervals"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
