"""Measure complete Wine client runs after verifying DiskCache and FXCC coverage."""

import hashlib
from itertools import permutations
import json
from pathlib import Path
import re
from statistics import median, quantiles

if __package__:
    from . import foc_probe as probe
else:
    import foc_probe as probe

_MODES = {"jit": {}, "disk": probe._DISK, "offline": probe._OFFLINE}
# Balance both position and order. Reverse the list on the second pass.
_ORDERS = tuple(permutations(_MODES))
_ORDERS += _ORDERS[::-1]
_MAIN_MODES = {**_MODES, "main": probe._MAIN}
# Each mode appears in each position and immediately follows every other mode.
_MAIN_ORDERS = (
    ("jit", "disk", "main", "offline"),
    ("disk", "offline", "jit", "main"),
    ("offline", "main", "disk", "jit"),
    ("main", "jit", "offline", "disk"),
) * 3


def summarize(rows, *, main=False):
    """Rows are complete sets in run order, with elapsed time in ns."""
    modes, orders = (_MAIN_MODES, _MAIN_ORDERS) if main else (_MODES, _ORDERS)
    if len(rows) != len(orders):
        raise ValueError("Missing timed rounds")
    for expected, row in zip(orders, rows):
        if tuple(row) != expected or any(type(t) is not int or t <= 0 for t in row.values()):
            raise ValueError("Incomplete or out-of-order timing data")

    def compare(mode, baselines):
        return {
            baseline: {
                "median_paired_speedup": median(row[baseline] / row[mode] for row in rows),
                "median_ms_saved": median(row[baseline] - row[mode] for row in rows) / 1e6,
                "wins": sum(row[mode] < row[baseline] for row in rows),
            } for baseline in baselines
        }

    return {
        "rounds": len(rows),
        "median_ms": {mode: median(row[mode] for row in rows) / 1e6 for mode in modes},
        "offline_vs": compare("offline", ("jit", "disk")),
        **({"main_vs": compare("main", ("jit", "disk", "offline"))} if main else {}),
        # Preserve order even if an outer JSON serializer sorts keys.
        "runs_ns": [list(row.items()) for row in rows],
    }


def measure(transport, report: dict, output_dir: Path) -> dict:
    """Time fresh children with a shared private wineserver and no trace prints."""
    wide, large = report.get("wide", False), report.get("large", False)
    if not (wide or large):
        raise ValueError("Timing requires the wide or large correctness run")
    name, checksum = probe.probe_identity(wide=wide, large=large)
    label_prefix = f"{name} base=".encode()
    output_pattern = re.compile(rb"^" + label_prefix + rb"([0-9a-f]{16}) result=" + checksum.encode() + rb" variant=0\r?$", re.M)
    cache = report["cache"]
    stages = report["stages"]
    main = report.get("main_replay_supported") is True
    modes, orders = (_MAIN_MODES, _MAIN_ORDERS) if main else (_MODES, _ORDERS)
    warmed = [v for k, v in stages.items() if k.startswith("disk-warm")]
    if (not warmed or warmed[-1]["jit"] or warmed[-1]["disk_installed"] != stages["jit"]["jit"]):
        raise ValueError("Full DiskCache coverage is required before timing")
    if main and (stages["main-replay"]["offline_installed"] != cache["entries"]
                 or stages["main-replay"]["jit"] or not stages["main-replay"]["codemap_unchanged"]):
        raise ValueError("Verified read-only main replay is required before timing")

    def trial(mode, round_number):
        label = f"time-{round_number:02d}-{mode}"
        env = {**probe._ENV, **modes[mode], "STRATOS_FEX_AOT_PROBE": "0", "FEX_SILENTLOG": "1"}
        with (output_dir / f"{label}.log").open("xb") as stream:
            status, output, ns = transport.timed_probe(env)
            stream.write(output)
        matches = output_pattern.findall(output)
        if (status != 0 or len(matches) != 1 or int(matches[0], 16) == 0
                or output.count(label_prefix) != 1 or b"FEX AOT probe:" in output
                or probe._MAIN_MARKER.encode() in output
                or re.search(rb"unhandled (?:page fault|exception)", output, re.I)
                or type(ns) is not int or ns <= 0):
            raise ValueError(f"{label}: invalid quiet run")
        return ns

    # Exercise each quiet path once before the balanced sequence.
    for mode in modes:
        trial(mode, 0)
    rows = [{mode: trial(mode, i) for mode in order} for i, order in enumerate(orders, 1)]

    # Verify the warm paths still have full coverage after the non-instrumented clients.
    post = {}
    references = {"disk": warmed[-1], "offline": stages["restored"]}
    if main:
        references["main"] = stages["main-replay"]
    for mode, reference in references.items():
        label = "post-" + mode
        codemap = transport.codemap_snapshot() if mode == "main" else None
        with (output_dir / f"{label}.log").open("xb") as stream:
            status, raw = transport.run([probe._PROBE], {**probe._ENV, **modes[mode]})
            stream.write(raw)
        if status:
            raise ValueError(f"{label}: non-zero exit")
        offline = mode != "disk"
        info = probe._check_guest(raw.decode("utf-8", "replace").replace("\r", ""), label,
                                  "offline" if offline else "disk", offline=offline, variant=0,
                                  cache_entries=cache["entries"], wide=wide, large=large, main=mode == "main")
        post[mode] = info
        keys = ("rvas", "module", "config", "offline_installed", "disk_installed")
        if info["jit"] or any(info[key] != reference[key] for key in keys):
            raise ValueError(f"{label}: cache coverage changed across the timed runs")
        if mode == "main":
            if transport.codemap_snapshot() != codemap:
                raise ValueError(f"{label}: main-only replay changed the code map")
            info["codemap_unchanged"] = True
    if hashlib.sha256(transport.read_cache(cache["filename"])).hexdigest() != cache["sha256"]:
        raise ValueError("The offline cache changed during timing")
    return {**summarize(rows, main=main), "post": post}


def _read_device_run(directory: Path) -> tuple[dict, dict, dict]:
    return tuple(
        json.loads((directory / f"{name}.json").read_bytes())
        for name in ("report", "status", "thermal")
    )


def _quartiles_ms(values):
    first, _, third = quantiles(values, n=4, method="inclusive")
    return [first / 1e6, third / 1e6]


def summarize_device(directory: Path) -> dict:
    """Read a completed four-mode device run and verify it before scoring."""
    return _summarize_device(*_read_device_run(directory))


def _summarize_device(report: dict, status: dict, thermal: dict) -> dict:
    if ("failure" not in status or status["failure"] is not None
            or status.get("wine_stopped") is not True or status.get("cleanup") is not True):
        raise ValueError("Device run did not finish and clean up successfully")
    before, after = status.get("registry_before"), status.get("registry_after")
    if (not isinstance(before, dict) or set(before) != {"system.reg", "user.reg", "userdef.reg"}
            or before != after or any(not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                                      for digest in before.values())):
        raise ValueError("Original Wine registry checksums are incomplete or changed")

    fixture = report.get("sample")
    version = report.get("version")
    if (not isinstance(version, str) or not re.fullmatch(r"[a-f0-9]{40}", version)
            or report.get("main_replay_supported") is not True
            or fixture not in ("wide", "large") or report.get(fixture) is not True):
        raise ValueError("Expected a four-mode wide or large device report")
    timing = report.get("timing", {})
    if timing.get("rounds") != len(_MAIN_ORDERS):
        raise ValueError("Device report lacks twelve completed timing rounds")
    runs = timing["runs_ns"]
    if len(runs) != len(_MAIN_ORDERS):
        raise ValueError("Incorrect number of device timing rounds")
    for row, order in zip(runs, _MAIN_ORDERS, strict=True):
        if tuple(mode for mode, _ in row) != order:
            raise ValueError("Device timing order is incomplete or out of sequence")
    rows = [dict(row) for row in runs]
    paired = summarize(rows, main=True)

    cache = report["cache"]
    cache_entries = cache["entries"]
    input_units = report["stages"]["jit"]["jit"]
    post = timing["post"]
    if (type(cache_entries) is not int or type(input_units) is not int or not 0 < input_units <= cache_entries
            or cache["blocks"] != input_units
            or set(post) != {"disk", "offline", "main"}
            or any(post[mode]["jit"] != 0 for mode in post)
            or post["disk"]["disk_installed"] != input_units
            or post["disk"]["offline_installed"] != 0
            or any(post[mode]["disk_installed"] != 0 for mode in ("offline", "main"))
            or any(post[mode]["offline_installed"] != cache_entries for mode in ("offline", "main"))
            or post["main"].get("codemap_unchanged") is not True):
        raise ValueError("Post-timing cache coverage is incomplete")

    warmup_modes = tuple(_MAIN_MODES)
    expected_samples = [(mode, None) for mode in warmup_modes]
    expected_samples.extend((mode, duration) for row in runs for mode, duration in row)
    samples = status["timing_cpu"]
    if len(samples) != len(expected_samples):
        raise ValueError("Expected four warmups and 48 scored device CPU samples")

    memory_fields = {"max_rss_kib", "minor_faults", "major_faults"}
    has_memory = bool(memory_fields & samples[0].keys())
    if "timing_clock_sha256" in status:
        clock_digest = status["timing_clock_sha256"]
        if not has_memory or not isinstance(clock_digest, str) or not re.fullmatch(r"[a-f0-9]{64}", clock_digest):
            raise ValueError("Native timer identity or memory accounting is incomplete")
    for index, (sample, (mode, expected_elapsed)) in enumerate(zip(samples, expected_samples, strict=True), 1):
        elapsed, user, system = (sample[key] for key in ("elapsed_ns", "user_ns", "system_ns"))
        if (type(sample["sample"]) is not int or sample["sample"] != index or sample["mode"] != mode
                or type(elapsed) is not int or elapsed <= 0
                or (expected_elapsed is not None and elapsed != expected_elapsed)
                or any(type(value) is not int or value < 0 for value in (user, system))):
            raise ValueError(f"Invalid CPU accounting or duration on device sample {index}")
        observed = memory_fields & sample.keys()
        if (observed != (memory_fields if has_memory else set())
                or any(type(sample[key]) is not int or sample[key] < 0 for key in observed)):
            raise ValueError(f"Invalid or incomplete memory accounting on device sample {index}")

    readings = thermal.get("thermal")
    if thermal.get("thermal_rejection") or not readings or readings[0].get("phase") != "preflight":
        raise ValueError("Device thermal history is missing or rejected")
    caps = None
    timed_phases = []
    for item in readings:
        phase, reading = item["phase"], item["sample"]
        current_caps = tuple(reading.get(f"cpu{core}_cap_kHz", "") for core in (5, 6))
        if (reading.get("status") != "0" or reading.get("wakefulness") != "Awake"
                or any(not isinstance(cap, str) or not re.fullmatch(r"[1-9][0-9]*", cap) for cap in current_caps)
                or (caps is not None and caps != current_caps)):
            raise ValueError(f"Device wakefulness, thermal status, or CPU caps changed at {phase}")
        caps = current_caps
        if phase in ("before-timed-probe", "after-timed-probe"):
            timed_phases.append(phase)
    if timed_phases != ["before-timed-probe", "after-timed-probe"] * len(expected_samples):
        raise ValueError("Missing paired device thermal readings")

    scores = {}
    scored = samples[len(warmup_modes):]
    for mode in _MAIN_MODES:
        selected = [sample for sample in scored if sample["mode"] == mode]
        wall = [sample["elapsed_ns"] for sample in selected]
        cpu = [sample["user_ns"] + sample["system_ns"] for sample in selected]
        scores[mode] = {
            "samples": len(selected),
            "wall_median_ms": median(wall) / 1e6,
            "wall_quartiles_ms": _quartiles_ms(wall),
            "wall_min_ms": min(wall) / 1e6,
            "wall_max_ms": max(wall) / 1e6,
            "cpu_median_ms": median(cpu) / 1e6,
            "user_median_ms": median(sample["user_ns"] for sample in selected) / 1e6,
            "system_median_ms": median(sample["system_ns"] for sample in selected) / 1e6,
        }
        if has_memory:
            measured_peaks = [sample["max_rss_kib"] for sample in selected]
            scores[mode].update({
                "peak_rss_median_kib": median(measured_peaks),
                "peak_rss_max_kib": max(measured_peaks),
                "minor_faults_median": median(sample["minor_faults"] for sample in selected),
                "major_faults_median": median(sample["major_faults"] for sample in selected),
            })

    for baseline, comparison in paired["main_vs"].items():
        deltas = [row[baseline] - row["main"] for row in rows]
        comparison["ties"] = deltas.count(0)
        comparison["losses"] = sum(delta < 0 for delta in deltas)
        comparison["paired_ms_saved_quartiles"] = _quartiles_ms(deltas)

    return {
        "sample": fixture,
        "version": version,
        "scored_rounds": len(rows),
        "warmups_excluded": len(warmup_modes),
        "thermal_observations": len(readings),
        "cpu_cap_kHz": {f"cpu{core}": int(cap) for core, cap in zip((5, 6), caps, strict=True)},
        "guest_units": input_units,
        "offline_entries": cache_entries,
        "modes": scores,
        "main_vs": paired["main_vs"],
    }


def merge_device_runs(first: Path, second: Path) -> dict:
    """Compare 24 matched groups within two independently validated runs."""
    if first.resolve() == second.resolve():
        raise ValueError("Expected two distinct device run directories")
    records = [_read_device_run(path) for path in (first, second)]
    checked = [_summarize_device(*record) for record in records]
    a, b = checked
    keys = ("sample", "version", "cpu_cap_kHz", "guest_units", "offline_entries")
    if any(a[key] != b[key] for key in keys):
        raise ValueError("Device runs disagree on fixture, build, thermal caps, or coverage")

    first_report, first_status, _ = records[0]
    second_report, second_status, _ = records[1]
    sha = first_report["sha256"]
    if (not isinstance(sha, dict) or set(sha) != {"original", "changed", probe._DLL, probe._COMPILER}
            or sha != second_report["sha256"]
            or any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value) for value in sha.values())):
        raise ValueError("Device runs disagree on probe or paired PE checksums")
    if first_status.get("trial") and first_status["trial"] == second_status.get("trial"):
        raise ValueError("Device run identity was repeated")
    if first_status.get("timing_clock_sha256") != second_status.get("timing_clock_sha256"):
        raise ValueError("Device runs used different native timer builds")

    batches = [[dict(row) for row in record[0]["timing"]["runs_ns"]] for record in records]

    def fingerprints(rows):
        return {tuple(sorted(row.items())) for row in rows}

    seen = [fingerprints(rows) for rows in batches]
    if any(len(markers) != len(_MAIN_ORDERS) for markers in seen) or seen[0] & seen[1]:
        raise ValueError("Device timing data includes repeated pairs")
    rows = batches[0] + batches[1]
    comparisons = {}
    for candidate, baseline in (("main", "disk"), ("offline", "disk"), ("main", "offline"), ("main", "jit")):
        deltas = [row[baseline] - row[candidate] for row in rows]
        comparisons[f"{candidate}_vs_{baseline}"] = {
            "median_ms_saved": median(deltas) / 1e6,
            "paired_ms_saved_quartiles": _quartiles_ms(deltas),
            "wins": sum(delta > 0 for delta in deltas),
            "ties": deltas.count(0),
            "losses": sum(delta < 0 for delta in deltas),
        }
    return {
        **{key: a[key] for key in keys},
        "sha256": sha,
        "paired_rounds": len(rows),
        "comparisons": comparisons,
    }


def main(argv=None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Verify and summarize an ended four-mode FOC device run")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--merge", type=Path, help="verify a second run for the same fixture and combine its matched pairs")
    args = parser.parse_args(argv)
    try:
        summary = (merge_device_runs(args.directory, args.merge) if args.merge is not None
                   else summarize_device(args.directory))
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        print(f"FOC device timing rejected: {error}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
