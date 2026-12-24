#!/usr/bin/env python3
"""Report PICO startup stages, the 100-second limit, and the separate host ratio."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

if __package__:
    from . import boot_compare as boot, window_pressure as pressure
else:
    import boot_compare as boot
    import window_pressure as pressure

SECOND = pressure.SECOND
TARGET_NS = 100 * SECOND
WATCH_SLOP_NS = 2 * SECOND
CLOCK = "CLOCK_BOOTTIME"
WATCH_STAGES = {3: "vfs3_completed", 4: "vfs4_completed"}
MARK_STAGES = ("start_confirmed", "start_clicked")
MILESTONES = ("process_created", *WATCH_STAGES.values(), *MARK_STAGES, "menu_ready")
STAGES = tuple(zip(MILESTONES, MILESTONES[1:])) + (("vfs4_completed", "menu_ready"),)
EXIT = {"pass": 0, "fail": 1, "unverified": 2}


def identity(data):
    pid = data.get("pid")
    ticks = data.get("start_ticks")
    if type(pid) is not int or not 0 < pid < 2**64 or type(ticks) is not int or not 0 <= ticks < 2**64:
        raise ValueError("PICO marks and process records need valid pid and start_ticks")
    return pid, ticks, data.get("build_id")


def read_run(data, platform):
    run = boot.read_run(data, platform)
    if data.get("clock") != CLOCK:
        raise ValueError(f"{platform}: expected {CLOCK}")
    if (run.process_created is not None and run.menu_ready is not None
            and run.menu_ready.earliest_ns <= run.process_created.latest_ns):
        raise ValueError(f"{platform}: menu-ready bounds must follow the process-creation bounds")
    if platform == boot.PICO and run.process_created is not None:
        identity(data)
    return run


def read_marks(marks, pico):
    expected = {"schema_version", "clock", "pid", "start_ticks", "build_id", "milestones"}
    if (not isinstance(marks, dict) or set(marks) != expected or type(marks["schema_version"]) is not int
            or marks["schema_version"] != 1 or marks["clock"] != CLOCK):
        raise ValueError("expected same-run version 1 PICO marks with CLOCK_BOOTTIME")
    if identity(marks) != identity(pico):
        raise ValueError("PICO marks do not match the boot record's PID, start tick and build")
    values = marks["milestones"]
    if not isinstance(values, dict) or not set(values) <= set(MARK_STAGES):
        raise ValueError("marks may contain only start_confirmed and start_clicked")
    return {name: boot.read_bounds(value, name) for name, value in values.items() if value is not None}


def observed(bounds, source, **details):
    return {"bounds": asdict(bounds), "source": source, **details} if bounds is not None else None


def read_watch(text, created):
    rows, dropped_tail = pressure.table(text, ("age_s", "vfs_done", "vfs_last_s"))
    previous_age = -1
    previous_count = None
    last_lower_age = {}
    found = {}
    for row in rows:
        age = pressure.value(row, "age_s")
        if age is None or age <= previous_age or age > (2**64 - 1) // SECOND:
            raise ValueError("watch process ages must strictly increase and fit the clock range")
        previous_age = age
        count = pressure.value(row, "vfs_done")
        if count is None:
            continue
        if previous_count is not None and count < previous_count:
            raise ValueError("watch VFS completion count went backwards")
        previous_count = count
        for number, name in WATCH_STAGES.items():
            if count < number:
                last_lower_age[number] = age
            elif count == number and number in last_lower_age and name not in found:
                lower, upper = last_lower_age[number] * SECOND, age * SECOND
                bounds = boot.read_bounds({
                    "earliest_ns": created.earliest_ns + max(0, lower - WATCH_SLOP_NS),
                    "latest_ns": created.latest_ns + upper + WATCH_SLOP_NS,
                }, name)
                reported = row["vfs_last_s"]
                found[name] = observed(bounds, "caller_supplied_coarse_watch",
                                       watch_age_s=[last_lower_age[number], age],
                                       vfs_reported_duration_ns=pressure.seconds_ns(reported) if reported != "-" else None)
                cpu = pressure.value(row, "cpu_ms")
                ready = pressure.value(row, "runnable_ms")
                if cpu is not None and ready is not None:
                    found[name]["main_at_poll_ms"] = {"cpu": cpu, "runnable": ready}
    return found, dropped_tail


def main_between_polls(milestones):
    """Main thread schedstat between observations, not exact VFS boundaries."""
    start, end = (milestones[name] or {} for name in WATCH_STAGES.values())
    a, b = start.get("main_at_poll_ms"), end.get("main_at_poll_ms")
    if not a or not b:
        return None
    ages = [start["watch_age_s"][1], end["watch_age_s"][1]]
    delta = {key: b[key] - a[key] for key in a}
    if min(delta.values()) < 0 or sum(delta.values()) > (ages[1] - ages[0]) * 1000 + 2 * WATCH_SLOP_NS // 10**6:
        raise ValueError("inconsistent main thread counters between VFS polls")
    return {"poll_ages_s": ages, "cpu_ms": delta["cpu"], "runnable_ms": delta["runnable"]}


def stage_table(milestones):
    last_possible_earliest = 0
    for name in MILESTONES:
        item = milestones[name]
        if item is not None:
            bounds = item["bounds"]
            last_possible_earliest = max(last_possible_earliest, bounds["earliest_ns"])
            if last_possible_earliest > bounds["latest_ns"]:
                raise ValueError(f"{name} cannot follow the preceding startup marks")
    result = []
    for first, last in STAGES:
        start, end = (milestones[name] for name in (first, last))
        duration = None
        if start is not None and end is not None:
            lower, upper = (boot.Bounds(**item["bounds"]) for item in (start, end))
            duration = boot.report_duration(upper.since(lower))
        result.append({"from": first, "to": last, "duration": duration})
    return result


def budget_diagnostics(milestones, created):
    cumulative = dict.fromkeys(MILESTONES[1:])
    first_over_budget = None
    if created is not None:
        for name in cumulative:
            item = milestones[name]
            if item is None:
                continue
            elapsed = boot.Bounds(**item["bounds"]).since(created)
            lower, upper = elapsed.earliest_ns, elapsed.latest_ns
            cumulative[name] = {
                "elapsed_ns": boot.report_duration(elapsed),
                "remaining_ns": {"min_ns": max(0, TARGET_NS - upper), "max_ns": max(0, TARGET_NS - lower)},
                "over_budget_ns": {"min_ns": max(0, lower - TARGET_NS), "max_ns": max(0, upper - TARGET_NS)},
            }
            # Only flag observations whose entire elapsed interval exceeds the limit.
            if first_over_budget is None and lower > TARGET_NS:
                first_over_budget = name
    return {
        "limit_ns": TARGET_NS,
        "cumulative_from_process_created": cumulative,
        "first_definitely_over_budget": first_over_budget,
    }


def absolute(run):
    elapsed = run.elapsed
    issues = []
    verdict = "unverified"
    if run.process_created is None:
        issues.append("PICO game process creation is unverified")
    if run.menu_ready is None:
        issues.append("PICO full interactive main menu is unverified")
    if elapsed is not None:
        if elapsed.latest_ns <= TARGET_NS:
            verdict = "pass"
        elif elapsed.earliest_ns > TARGET_NS:
            verdict = "fail"
        else:
            issues.append("The elapsed-time bounds do not resolve the 100-second limit")
    return {
        "verdict": verdict,
        "limit_ns": TARGET_NS,
        "elapsed_including_manual_wait": boot.report_duration(elapsed),
        "reduction_required_ns": ({"min_ns": max(0, elapsed.earliest_ns - TARGET_NS),
                                    "max_ns": max(0, elapsed.latest_ns - TARGET_NS)} if elapsed else None),
        "acceptance_issues": issues,
    }


def host_ratio(pico, host_data=None, host_issue=None):
    if host_data is not None and host_issue is None:
        try:
            report = boot.compare(read_run(host_data, boot.HOST), pico)
        except ValueError as error:
            host_issue = str(error)
        else:
            return {key: value for key, value in report.items() if key != "pico"}
    return {
        "verdict": "unverified",
        "acceptance_issues": [host_issue or "No Linux Steam Proton startup observation supplied"],
        "max_pico_host_elapsed_ratio": boot.MAX_RATIO,
        "observed_elapsed_ratio": None,
        "observed_ratio_without_manual_wait": None,
        "host": None,
    }


def analyze(pico_data, *, host_data=None, host_issue=None, watch=None, marks=None):
    pico = read_run(pico_data, boot.PICO)
    milestones = dict.fromkeys(MILESTONES)
    milestones["process_created"] = observed(pico.process_created, "pico_boot_record")
    milestones["menu_ready"] = observed(pico.menu_ready, "confirmed_interactive_menu_record")
    diagnostics = []
    if watch is not None:
        if pico.process_created is None:
            diagnostics.append("Watch ages lack a verified process-creation origin")
        else:
            found, dropped_tail = read_watch(watch, pico.process_created)
            milestones.update(found)
            if dropped_tail:
                diagnostics.append("Ignored partial final watch row")
    if marks is not None:
        if pico.process_created is None:
            raise ValueError("auxiliary PICO marks require verified game process creation")
        for name, bounds in read_marks(marks, pico_data).items():
            milestones[name] = observed(bounds, "same_run_boottime_mark")
    return {
        "absolute_100s": absolute(pico),
        "host_2x": host_ratio(pico, host_data, host_issue),
        "pico": boot.report_run(pico),
        "clock": CLOCK,
        "milestones": milestones,
        "stages": stage_table(milestones),
        "main_between_vfs3_vfs4_polls": main_between_polls(milestones),
        "budget_diagnostics": budget_diagnostics(milestones, pico.process_created),
        "diagnostics": diagnostics,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pico", type=Path, help="pico_boot.py process/menu JSON")
    parser.add_argument("--host", type=Path, help="optional Linux Steam Proton process/menu JSON")
    parser.add_argument("--watch", type=Path, help="optional same-run numeric watch-boot.sh log")
    parser.add_argument("--marks", type=Path, help="optional same-run PICO BOOTTIME Start observations")
    opts = parser.parse_args(argv)
    host = None
    host_issue = None
    if opts.host is not None:
        try:
            host = boot.load_json(opts.host)
            if host is None:
                host_issue = "Linux Steam Proton observation is empty"
        except (OSError, ValueError) as error:
            host_issue = f"Invalid Linux Steam Proton observation: {error}"
    try:
        watch = opts.watch.read_text(encoding="utf-8") if opts.watch else None
        marks = boot.load_json(opts.marks) if opts.marks else None
        if opts.marks and marks is None:
            raise ValueError("PICO marks must be a JSON object")
        report = analyze(boot.load_json(opts.pico), host_data=host, host_issue=host_issue, watch=watch, marks=marks)
    except (OSError, ValueError) as error:
        print(f"boot_stages: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return EXIT[report["absolute_100s"]["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
