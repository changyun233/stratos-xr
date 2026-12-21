#!/usr/bin/env python3
"""Compare paired PICO pacing snapshots in bounded loading phases."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path

if __package__:
    from . import boot_compare as boot, window_alloc_report as alloc, window_budget as budget, window_pressure as pressure
else:
    import boot_compare as boot
    import window_alloc_report as alloc
    import window_budget as budget
    import window_pressure as pressure


SECOND = pressure.SECOND
PHASES = ("fourth_mount_to_menu", "last_wait_to_menu")
GAUGES = (*pressure.GAUGES, "anon_kib", "shmem_kib", "gpu_only_kib")
ALLOC_COUNTERS = tuple(
    f"{kind}_{field}" for kind in alloc.KINDS for field in ("allocs", "frees", "alloc_B", "free_B")
) + ("pace_started", "pace_finished", "pace_reserved_ms", "pace_finished_ms")


@dataclass(frozen=True)
class Run:
    created: boot.Bounds
    menu: boot.Bounds | None
    mount: boot.Bounds | None
    mount_source: str | None
    context: boot.BootRun
    rows: list
    samples: list
    bridges: list
    alignment_issue: str | None
    dropped_tail: dict
    last_running_ns: int | None


@dataclass(frozen=True)
class Limits:
    alloc_gap: int = 2_500_000_000
    pressure_gap: int = 2_500_000_000
    anchor_gap: int = 120 * SECOND
    max_width: int = 100_000_000


def bounds_list(bounds):
    return [bounds.earliest_ns, bounds.latest_ns] if bounds else None


def mount_age_from_watch(text):
    rows, _ = pressure.table(text, ("time", "age_s", "vfs_done", "vfs_last_s"))
    earlier = None
    previous_age = -1
    previous_count = 0
    for row in rows:
        age = pressure.value(row, "age_s")
        if age is None or age <= previous_age:
            raise ValueError("mount watch ages must be strictly increasing")
        previous_age = age
        count = pressure.value(row, "vfs_done")
        if count is None:
            continue
        if count < previous_count:
            raise ValueError("mount watch counts went backwards before the fourth group")
        previous_count = count
        if count == 3:
            earlier = age
        if count >= 4:
            if count != 4 or earlier is None or row["vfs_last_s"] == "-":
                raise ValueError("mount watch does not bracket an observed third-to-fourth group transition")
            pressure.seconds_ns(row["vfs_last_s"])
            return earlier, age
    return None


def press_samples(text):
    raw, _ = pressure.table(text, ("uptime_s", *pressure.COUNTERS, *pressure.GAUGES))
    samples, tail = pressure.read_pressure(text)
    return [
        pressure.Sample(sample.uptime_ns, sample.values | {
            key: pressure.value(row, key) for key in GAUGES if key not in pressure.GAUGES
        })
        for sample, row in zip(samples, raw, strict=True)
    ], tail


def read_run(directory, boot_path, limits=Limits(), *, mount_age=None, mount_boottime=None, watch=None,
             watch_slop=2 * SECOND, last_running_ns=None):
    record = boot.load_json(boot_path)
    created = pressure.read_creation(json.dumps(record))
    context = boot.read_run(record, boot.PICO)
    menu = context.menu_ready
    if menu and menu.earliest_ns <= created.latest_ns:
        raise ValueError("menu-ready bounds must follow process creation")
    if last_running_ns is not None and last_running_ns <= created.latest_ns:
        raise ValueError("last-running BOOTTIME must follow process creation")
    if sum(item is not None for item in (mount_age, mount_boottime, watch)) > 1:
        raise ValueError("supply only one fourth-mount observation source per run")
    mount_source = None
    if watch is not None:
        observed = mount_age_from_watch(budget.snapshot(watch, allow_append=True))
        if observed:
            lo, hi = observed
            mount_age = (max(0, lo * SECOND - watch_slop), hi * SECOND + watch_slop)
            mount_source = "coarse_watch_vfs_completed_count"
    mount = None
    if mount_age is not None:
        a, b = mount_age
        if not 0 <= a <= b:
            raise ValueError("invalid fourth-mount process-age bounds")
        mount_boottime = (created.earliest_ns + a, created.latest_ns + b)
        mount_source = mount_source or "supplied_process_age_bounds"
    if mount_boottime is not None:
        mount = boot.read_bounds(dict(zip(("earliest_ns", "latest_ns"), mount_boottime)), "fourth-mount")
        if mount.latest_ns < created.latest_ns:
            raise ValueError("fourth-mount bounds predate process creation")
        mount_source = mount_source or "supplied_boottime_bounds"

    paths = [path for path in directory.iterdir() if alloc.ALLOC_NAME.fullmatch(path.name)]
    if len(paths) != 1:
        raise ValueError("expected one original window-alloc Wine PID/device/tick filename in each snapshot")
    path, = paths
    alloc_text = budget.snapshot(path, allow_append=True)
    pressure_text = budget.snapshot(directory / "pressure.log", allow_append=True)
    rows, alloc_tail = alloc.allocation_rows(alloc_text)
    samples, pressure_tail = press_samples(pressure_text)
    bridges = []
    issue = None
    try:
        evidence = boot.load_json(directory / "anchors.json")
        bridges = alloc.bridges_from_evidence(evidence, path.name, alloc_text, pressure_text, record, created,
                                              limits.anchor_gap, limits.max_width)
        if not any(not item.rejection_reason for item in bridges):
            issue = "no accepted Wine QPC/BOOTTIME anchor interval"
    except (OSError, ValueError) as exc:
        issue = str(exc) if isinstance(exc, ValueError) else "missing or unreadable same-run clock anchors"
    return Run(created, menu, mount, mount_source, context, rows, samples, bridges, issue,
               {"allocation": alloc_tail, "pressure": pressure_tail}, last_running_ns)


def ranges_union(ranges):
    result = []
    for lo, hi in sorted(ranges):
        if hi <= lo:
            continue
        if result and lo <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], hi))
        else:
            result.append((lo, hi))
    return result


def shared_ranges(first, second):
    return ranges_union((max(a, c), min(b, d)) for a, b in first for c, d in second)


def contains(ranges, lo, hi):
    return any(a <= lo <= hi <= b for a, b in ranges)


def pressure_metrics(run, scopes, limits):
    samples = run.samples
    keep = [p for p in samples if contains(scopes, p.uptime().earliest_ns, p.uptime().latest_ns)]
    pairs = [(p, q) for p, q in zip(samples, samples[1:])
             if contains(scopes, p.uptime().earliest_ns, q.uptime().latest_ns)]
    support = ranges_union((p.uptime_ns, q.uptime().latest_ns) for p, q in pairs
                           if q.uptime_ns - p.uptime_ns <= limits.pressure_gap)
    counters = {}
    for key in pressure.COUNTERS:
        metric = pressure.summarize_metric(key, keep, pairs, run.created, limits.pressure_gap)
        counters[key] = {field: metric[field] for field in ("observed_delta", "valid_span_s", "skipped_intervals")}
        if metric["valid_span_s"]:
            counters[key]["observed_per_s"] = metric["observed_delta"] / metric["valid_span_s"]
    gauges = {}
    for key in GAUGES:
        points = [p for p in keep if p.values[key] is not None]
        gauges[key] = {
            "first": points[0].endpoint(run.created, key),
            "last": points[-1].endpoint(run.created, key),
            "min": min(points, key=lambda p: p.values[key]).endpoint(run.created, key),
            "max": max(points, key=lambda p: p.values[key]).endpoint(run.created, key),
        } if points else None
    return {
        "samples": len(keep),
        "support_boottime_ns": support,
        "gaps_boottime_ns": [(p.uptime_ns, q.uptime_ns) for p, q in pairs
                             if q.uptime_ns - p.uptime_ns > limits.pressure_gap],
        "counters": counters,
        "gauges_kib": gauges,
    }


def qpc_bounds(run, a, b, limits):
    offset = alloc.event_offset(run.bridges, a, b, limits.max_width)
    return (a + offset[0], b + offset[1]) if offset else None


def allocation_metrics(run, scopes, limits):
    rows = run.rows
    keep = []
    for row in rows:
        ts = row["timestamp_ns"]
        stamps = qpc_bounds(run, ts, ts, limits)
        if stamps and contains(scopes, *stamps):
            keep.append(row)
    support, gaps, used, crossing = [], [], [], 0
    for left, right in zip(rows, rows[1:]):
        lo, hi = left["timestamp_ns"], right["timestamp_ns"]
        if lo == hi:
            continue
        stamps = qpc_bounds(run, lo, hi, limits)
        if hi - lo > limits.alloc_gap:
            if stamps and any(a < stamps[1] and stamps[0] < b for a, b in scopes):
                gaps.append({"qpc_ns": [lo, hi], "possible_boottime_ns": stamps})
            continue
        if not stamps or not contains(scopes, *stamps):
            continue
        # The overlap is supported for all offsets in the pair's accepted envelope.
        min_offset, max_offset = stamps[0] - lo, stamps[1] - hi
        if lo + max_offset < hi + min_offset:
            support.append((lo + max_offset, hi + min_offset))
        else:
            crossing += 1
        used.append((left, right))
    # Merge adjacent pair support across a clock bracket before subtracting offset uncertainty once.
    # Such pairs already passed the whole-interval inclusion test; no deltas cross omitted pairs.
    grouped = ranges_union((a["timestamp_ns"], b["timestamp_ns"]) for a, b in used)
    for a, b in grouped:
        stamps = qpc_bounds(run, a, b, limits)
        if stamps:
            support.append((a + stamps[1] - b, b + stamps[0] - a))
    reported_peaks = [b["peak_B"] for a, b in used if b["peak_B"] > a["peak_B"]]
    return {
        "samples": len(keep), "delta_pairs": len(used),
        "valid_span_qpc_ns": sum(b["timestamp_ns"] - a["timestamp_ns"] for a, b in used),
        "pairs_narrower_than_clock_envelope": crossing,
        "support_boottime_ns": ranges_union(support),
        "gaps": gaps,
        "sampled_live_max_B": max((row["live_B"] for row in keep), default=None),
        "sampled_kind_live_max_B": {
            kind: max((row[f"{kind}_live_B"] for row in keep), default=None) for kind in alloc.KINDS
        },
        "highest_reported_new_peak_B": max(reported_peaks, default=None),
        "cumulative_peak_at_last_observed_B": keep[-1]["peak_B"] if keep else None,
        "counter_deltas": {key: sum(b[key] - a[key] for a, b in used) if used else None for key in ALLOC_COUNTERS},
    }


def observed_wait(run, limits):
    row = run.rows[-1]
    ts = row["pace_last_finish_ns"]
    if not row["pace_enabled"] or not ts:
        return None, "no pacing wait completion observed"
    stamps = qpc_bounds(run, ts, ts, limits)
    if not stamps:
        return None, "last observed wait is outside accepted clock anchors"
    if stamps[0] < run.created.latest_ns:
        return None, "last observed wait clock bounds overlap process creation"
    return boot.Bounds(*stamps), None


def phase(run, start, source, limits, reason=None):
    menu = run.menu
    report = {
        "status": "unavailable", "reason": reason or ("missing menu-ready observation" if menu is None else None),
        "start_source": source, "start_boottime_ns": bounds_list(start), "menu_boottime_ns": bounds_list(menu),
        "start_age_ns": bounds_list(start.since(run.created)) if start else None,
        "menu_age_ns": bounds_list(menu.since(run.created)) if menu else None,
    }
    if start and menu:
        if menu.earliest_ns <= start.latest_ns:
            report["reason"] = "start and menu bounds do not establish a positive interval"
        else:
            lo, hi = start.latest_ns, menu.earliest_ns
            report.update(
                status="bounded", reason=None,
                duration_ns=bounds_list(menu.since(start)), certain_boottime_ns=[lo, hi],
                pressure=pressure_metrics(run, [(lo, hi)], limits),
                allocation=allocation_metrics(run, [(lo, hi)], limits),
            )
    elif start and run.last_running_ns is not None and start.latest_ns < run.last_running_ns:
        lo, hi = start.latest_ns, run.last_running_ns
        witness = next((p for p in run.samples if p.uptime_ns == hi), None)
        pressure_end = witness.uptime().latest_ns if witness else hi
        report["right_censored"] = {
            "end_source": "supplied_last_running_boottime",
            "certain_boottime_ns": [lo, hi],
            "independently_observed_pressure_endpoint": witness.endpoint(run.created) if witness else None,
            "pressure": pressure_metrics(run, [(lo, pressure_end)], limits),
            "allocation": allocation_metrics(run, [(lo, hi)], limits),
        }
    return report


def run_report(run, limits):
    observed, reason = observed_wait(run, limits)
    row = run.rows[-1]
    settled = observed is not None and row["pace_pending"] == 0 and (row["pace_exhausted"] or row["final"])
    if observed and not settled:
        reason = "capture does not establish the final settled pacing wait"
    wait = observed if settled or run.menu is None else None
    captures = alloc.allocation_summary(run.rows, limits.alloc_gap, run.dropped_tail["allocation"])
    return {
        "build_id": run.context.build_id, "cache_state": run.context.cache_state,
        "clock_alignment_issue": run.alignment_issue,
        "clock_intervals": [{
            "qpc_ns": [b.first_qpc_ns, b.last_qpc_ns],
            "offset_ns": [b.min_offset_ns, b.max_offset_ns],
            "rejection_reason": b.rejection_reason,
        } for b in run.bridges],
        "dropped_unterminated_row": run.dropped_tail,
        "allocation_capture": {key: captures[key] for key in ("samples", "qpc_bounds_ns", "sampling_gaps")},
        "latest_pacing_snapshot": {key: value for key, value in row.items() if key.startswith("pace_")},
        "last_observed_wait_boottime_ns": bounds_list(observed),
        "settled_pacing_wait_observed": bool(settled),
        "phases": {
            PHASES[0]: phase(run, run.mount, run.mount_source, limits,
                             None if run.mount else "no fourth-mount observation"),
            PHASES[1]: phase(run, wait, "settled_pacing_wait_qpc" if settled else "last_observed_wait_qpc",
                             limits, reason),
        },
    }


def relative_support(support, menu):
    return ranges_union((a - menu.earliest_ns, b - menu.latest_ns) for a, b in support)


def scopes_from_relative(target, menu):
    return ranges_union((a + menu.latest_ns, b + menu.earliest_ns) for a, b in target)


def difference(a, b):
    return b - a if a is not None and b is not None else None


def matched_deltas(kind, baseline, candidate):
    if kind == "allocation":
        return {"sampled_live_max_B": difference(baseline["sampled_live_max_B"], candidate["sampled_live_max_B"])}
    gauge_delta = {}
    for name in GAUGES:
        a, b = baseline["gauges_kib"][name], candidate["gauges_kib"][name]
        gauge_delta[name] = {key: b[key]["value"] - a[key]["value"] for key in ("min", "max")} if a and b else None
    return {
        "gauges_kib": gauge_delta,
        "counter_rates_per_s": {
            name: difference(baseline["counters"][name].get("observed_per_s"),
                             candidate["counters"][name].get("observed_per_s"))
            for name in pressure.COUNTERS
        },
    }


def matched_metrics(baseline, candidate, first, second, first_origin, second_origin, limits):
    output = {}
    for key, metrics in (("pressure", pressure_metrics), ("allocation", allocation_metrics)):
        common = shared_ranges(relative_support(first[key]["support_boottime_ns"], first_origin),
                               relative_support(second[key]["support_boottime_ns"], second_origin))
        before = metrics(baseline, scopes_from_relative(common, first_origin), limits)
        after = metrics(candidate, scopes_from_relative(common, second_origin), limits)
        output[key] = {
            "common_relative_ns": common,
            "status": "observed" if before["samples"] and after["samples"] else "insufficient_coverage",
            "baseline": before, "candidate": after,
            "candidate_minus_baseline": matched_deltas(key, before, after),
        }
    return output


def compare(baseline, candidate=None, limits=Limits()):
    base = run_report(baseline, limits)
    result = {
        "schema_version": 1, "baseline": base, "candidate": None, "comparison": None,
        "notes": [
            "Windows use the latest possible start and earliest possible menu observation.",
            "A completed-count watch brackets the observed count transition, with approximate process age.",
            "Pressure is device-wide. Allocation bytes are explicit Vulkan accounting.",
            "Counter deltas cover observed consecutive pairs only. Requested waits may overlap.",
            "Cumulative allocation peaks can precede a phase. Sampled peaks can miss in-between peaks.",
            "Common windows match offsets from each menu bracket and omit unsampled bands; the source runs are observational.",
            "With no menu, a supplied last-running observation can bound a separate incomplete diagnostic.",
        ],
    }
    if candidate is None:
        return result
    trial = run_report(candidate, limits)
    result["candidate"] = trial
    phases = {}
    for name in PHASES:
        l, r = base["phases"][name], trial["phases"][name]
        if "duration_ns" not in l or "duration_ns" not in r:
            p = {"status": "unavailable", "reason": "both runs need ordered phase bounds"}
            first, second = (data if "duration_ns" in data else data.get("right_censored") for data in (l, r))
            if first and second:
                p["start_matched_diagnostic"] = matched_metrics(
                    baseline, candidate, first, second, boot.Bounds(*l["start_boottime_ns"]),
                    boot.Bounds(*r["start_boottime_ns"]), limits,
                )
            phases[name] = p
            continue
        p = {
            "status": "bounded",
            "candidate_minus_baseline_duration_ns": [
                r["duration_ns"][0] - l["duration_ns"][1], r["duration_ns"][1] - l["duration_ns"][0],
            ],
        }
        p["menu_matched"] = matched_metrics(baseline, candidate, l, r, baseline.menu, candidate.menu, limits)
        phases[name] = p
    result["comparison"] = {
        "same_known_build": bool(base["build_id"] and base["build_id"] == trial["build_id"]),
        "same_known_cache_state": base["cache_state"] != "unknown" and base["cache_state"] == trial["cache_state"],
        "phases": phases,
    }
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", metavar=("SNAPSHOT_DIR", "BOOT_JSON"), type=Path, nargs=2, required=True)
    parser.add_argument("--candidate", metavar=("SNAPSHOT_DIR", "BOOT_JSON"), type=Path, nargs=2)
    for name in ("baseline", "candidate"):
        source = parser.add_mutually_exclusive_group()
        source.add_argument(f"--{name}-watch", type=Path, help="same-run numeric watch-boot.sh log")
        source.add_argument(f"--{name}-mount-age", nargs=2, metavar=("EARLIEST", "LATEST"), help="seconds after creation")
        source.add_argument(f"--{name}-mount-boottime", nargs=2, metavar=("EARLIEST", "LATEST"), help="device uptime seconds")
        parser.add_argument(f"--{name}-last-running-boottime", metavar="SECONDS",
                            help="conservative end of a diagnostic when no menu was reached")
    for option, default in (("alloc-gap", "2.5"), ("pressure-gap", "2.5"), ("anchor-gap", "120"),
                            ("max-width", "0.1"), ("watch-slop", "2")):
        parser.add_argument(f"--{option}", default=default, metavar="SECONDS")
    args = parser.parse_args(argv)
    try:
        limits = Limits(*(pressure.seconds_ns(getattr(args, k)) for k in
                          ("alloc_gap", "pressure_gap", "anchor_gap", "max_width")))
        if not all(vars(limits).values()):
            raise ValueError("clock/gap limits must be positive")
        runs = []
        for name in ("baseline", "candidate"):
            source = {kind: getattr(args, f"{name}_{kind}") for kind in ("watch", "mount_age", "mount_boottime")}
            last_running = getattr(args, f"{name}_last_running_boottime")
            source["last_running_ns"] = pressure.seconds_ns(last_running) if last_running is not None else None
            for key in ("mount_age", "mount_boottime"):
                if source[key] is not None:
                    source[key] = tuple(map(pressure.seconds_ns, source[key]))
            paths = getattr(args, name)
            if paths is None:
                if any(value is not None for value in source.values()):
                    raise ValueError("candidate mount evidence requires a candidate snapshot")
                runs.append(None)
            else:
                runs.append(read_run(*paths, limits, **source, watch_slop=pressure.seconds_ns(args.watch_slop)))
        result = compare(*runs, limits)
    except (OSError, UnicodeError):
        parser.error("unable to read a numeric input snapshot")
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
