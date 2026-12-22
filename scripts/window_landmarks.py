#!/usr/bin/env python3
"""Describe 2400/2800 MiB GfxTotal landmarks in one post-VFS4 pressure log."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path

if __package__:
    from . import boot_compare as boot, window_budget as budget, window_pressure as pressure
else:
    import boot_compare as boot
    import window_budget as budget
    import window_pressure as pressure


SECOND = pressure.SECOND
LEVELS_MIB = (2400, 2800)
GAUGES = pressure.GAUGES
COUNTERS = ("swapin", "swapout", "majfault", "scan_direct")
REQUIRED = ("uptime_s", *GAUGES, "swapin", "swapout")
DEFAULT_GAP_NS = 2_500_000_000


def bounds(sample):
    clock = sample.uptime()
    return [clock.earliest_ns, clock.latest_ns]


def point(sample, created):
    age = sample.age(created)
    return {
        "boottime_ns": bounds(sample), "process_age_ns": [age.earliest_ns, age.latest_ns],
        "gauges_kib": {name: sample.values[name] for name in GAUGES},
    }


def sample_gaps(samples, max_gap):
    return [
        {"before_boottime_ns": bounds(a), "after_boottime_ns": bounds(b),
         "printed_spacing_ns": b.uptime_ns - a.uptime_ns}
        for a, b in zip(samples, samples[1:]) if b.uptime_ns - a.uptime_ns > max_gap
    ]


def first_streak(samples, level_mib, max_gap):
    threshold = level_mib * 1024
    length = 0
    for i, row in enumerate(samples):
        if i and row.uptime_ns - samples[i - 1].uptime_ns > max_gap:
            length = 0
        gfx = row.values["gfx_total_kib"]
        length = length + 1 if gfx is not None and gfx >= threshold else 0
        if length == 3:
            return i - 2, 0
    return None, length


def time_metrics(samples, created, max_gap):
    pairs = list(zip(samples, samples[1:]))
    gauges = {}
    for key in GAUGES:
        missing = sum(s.values[key] is None for s in samples)
        gauges[key] = {"missing_samples": missing, "min": None, "max": None}
        if samples and not missing:
            metric = pressure.summarize_metric(key, samples, pairs, created, max_gap)
            gauges[key].update(min=metric["min"], max=metric["max"])
    counters = {}
    for key in COUNTERS:
        metric = pressure.summarize_metric(key, samples, pairs, created, max_gap)
        delta = metric["observed_delta"]
        valid = bool(pairs) and metric["valid_intervals"] == len(pairs)
        duration_ns = samples[-1].uptime_ns - samples[0].uptime_ns if valid else None
        counters[key] = {
            "status": "observed" if valid else "insufficient_counter_coverage",
            "missing_samples": sum(s.values[key] is None for s in samples),
            "skipped_intervals": metric["skipped_intervals"],
            "delta": delta if valid else None,
            "printed_elapsed_ns": duration_ns,
            "per_second": delta * SECOND / duration_ns if valid else None,
        }
    return {"sampled_gauges_kib": gauges, "system_counters": counters}


def landmark_window(samples, index, created, seconds, max_gap):
    anchor = samples[index]
    lo, hi = bounds(anchor)
    other_lo, other_hi = lo + seconds * SECOND, hi + seconds * SECOND
    if seconds < 0:
        earliest = other_lo
        latest = hi
        interior = [other_hi, lo]
        left = next((i for i in range(index - 1, -1, -1) if samples[i].uptime().latest_ns <= other_lo), None)
        right = index
    else:
        earliest = lo
        latest = other_hi
        interior = [hi, other_lo]
        left = index
        right = next((i for i in range(index + 1, len(samples)) if samples[i].uptime_ns >= other_hi), None)

    coverage_samples = samples[left if left is not None else 0:right + 1 if right is not None else len(samples)]
    inside = [s for s in coverage_samples
              if s is anchor or interior[0] <= s.uptime_ns <= s.uptime().latest_ns <= interior[1]]
    gaps = sample_gaps(coverage_samples, max_gap)
    reasons = []
    if left is None:
        reasons.append("left_censored")
    if right is None:
        reasons.append("right_censored")
    if gaps:
        reasons.append("sampling_gap")
    if len(inside) < 2:
        reasons.append("fewer_than_two_in_window_samples")
    return {
        "duration_requested_s": abs(seconds),
        "requested_envelope_boottime_ns": [earliest, latest],
        "in_window_sample_count": len(inside),
        "first_in_window_boottime_ns": bounds(inside[0]) if inside else None,
        "last_in_window_boottime_ns": bounds(inside[-1]) if inside else None,
        "left_bracket_boottime_ns": bounds(samples[left]) if left is not None else None,
        "right_bracket_boottime_ns": bounds(samples[right]) if right is not None else None,
        "gaps": gaps,
        "coverage": "incomplete" if reasons else "complete",
        "incomplete_reasons": reasons,
        "metrics": None if reasons else time_metrics(inside, created, max_gap),
    }


def analyze(samples, created, vfs4_min_ns, *, end_ns=None, menu_start_ns=None, max_gap=DEFAULT_GAP_NS,
            dropped_tail=False):
    if not created.latest_ns <= vfs4_min_ns <= pressure.MAX_U64:
        raise ValueError("VFS4 BOOTTIME lower bound must follow process creation")
    if end_ns is not None and not vfs4_min_ns < end_ns <= pressure.MAX_U64:
        raise ValueError("end BOOTTIME must follow the VFS4 lower bound")
    if menu_start_ns is not None and menu_start_ns <= vfs4_min_ns:
        raise ValueError("earliest menu-ready time must follow the VFS4 lower bound")
    if not 0 < max_gap <= pressure.MAX_U64:
        raise ValueError("maximum sample gap must be positive")
    limits = [(samples[-1].uptime().latest_ns, "capture_end")]
    if end_ns is not None:
        limits.append((end_ns, "supplied_end"))
    if menu_start_ns is not None:
        limits.append((menu_start_ns, "earliest_menu_ready"))
    scope_end, end_source = min(limits, key=lambda item: item[0])
    eligible = [s for s in samples if vfs4_min_ns <= s.uptime_ns and s.uptime().latest_ns <= scope_end]

    landmarks = {}
    for level in LEVELS_MIB:
        index, tail = first_streak(eligible, level, max_gap)
        if index is None:
            landmarks[str(level)] = {
                "observation": "not_observed", "unconfirmed_qualifying_tail_samples": tail,
            }
            continue
        anchor, confirmation = eligible[index], eligible[index + 2]
        prior = eligible[index - 1] if index else None
        # A consecutive lower point brackets an observed transition, not the absence of earlier crossings.
        previous_lower = (
            prior is not None and anchor.uptime_ns - prior.uptime_ns <= max_gap
            and prior.values["gfx_total_kib"] is not None and prior.values["gfx_total_kib"] < level * 1024
        )
        landmarks[str(level)] = {
            "observation": "first_three_consecutive_samples",
            "first_sample": point(anchor, created),
            "confirmation_sample": point(confirmation, created),
            "previous_consecutive_below_threshold_boottime_ns": bounds(prior) if previous_lower else None,
            "before_15s": landmark_window(eligible, index, created, -15, max_gap),
            "after_30s": landmark_window(eligible, index, created, 30, max_gap),
        }
    return {
        "clock": "CLOCK_BOOTTIME",
        "process_created": asdict(created),
        "vfs4_boottime_lower_bound_ns": vfs4_min_ns,
        "target_end_boottime_ns": scope_end,
        "target_end_source": end_source,
        "selected_samples": len(eligible),
        "max_gap_ns": max_gap,
        "capture_boottime_envelope_ns": [samples[0].uptime_ns, samples[-1].uptime().latest_ns],
        "capture_starts_after_vfs4_lower_bound": samples[0].uptime_ns > vfs4_min_ns,
        "dropped_unterminated_pressure_row": dropped_tail,
        "selected_boottime_envelope_ns": [eligible[0].uptime_ns, eligible[-1].uptime().latest_ns] if eligible else None,
        "sampling_gaps": sample_gaps(eligible, max_gap),
        "selected_samples_missing_gfx_total": sum(s.values["gfx_total_kib"] is None for s in eligible),
        "landmarks_mib": landmarks,
        "notes": [
            "Use the same-run capture and VFS4 lower bound. System pressure rows carry no process identity.",
            "Landmarks are first observed runs of three samples, with no inference about unobserved crossings.",
            "Window coverage requires bracketing both edges within the target span and no oversized sampling gap.",
            "Only fully enclosed samples contribute; counter rates use the observed sample span. There is no interpolation.",
            "System-wide SwapFree and GfxTotal are diagnostic measurements. The log cannot establish a loading or performance pass.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pressure_log", type=Path, help="same-run watch-window-pressure.sh log")
    parser.add_argument("--boot-record", required=True, type=Path, help="same-run PICO startup JSON")
    parser.add_argument("--vfs4-min-boottime", required=True, metavar="SECONDS", help="VFS4 lower bound in device uptime seconds")
    parser.add_argument("--end-boottime", metavar="SECONDS", help="optional independently observed endpoint before exit")
    parser.add_argument("--max-gap", default="2.5", metavar="SECONDS", help="maximum allowed printed sample spacing")
    args = parser.parse_args(argv)
    try:
        record = boot.load_json(args.boot_record)
        created = pressure.read_creation(json.dumps(record))
        menu = boot.read_bounds(record["menu_ready"], "menu_ready") if record.get("menu_ready") is not None else None
        text = budget.snapshot(args.pressure_log, allow_append=True)
        pressure.table(text, REQUIRED)
        samples, dropped = pressure.read_pressure(text)
        if samples[-1].uptime().latest_ns < created.earliest_ns:
            raise ValueError("pressure log ends before process creation")
        report = analyze(
            samples, created, pressure.seconds_ns(args.vfs4_min_boottime),
            end_ns=pressure.seconds_ns(args.end_boottime) if args.end_boottime is not None else None,
            menu_start_ns=menu.earliest_ns if menu else None,
            max_gap=pressure.seconds_ns(args.max_gap),
            dropped_tail=dropped,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
