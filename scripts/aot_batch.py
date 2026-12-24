#!/usr/bin/env python3
"""Validate a three-process device batch run and compare the six measured modes."""

import argparse
import json
import math
from pathlib import Path
import re
from statistics import median

if __package__:
    from .aot_sweep import verified_outputs
else:
    from aot_sweep import verified_outputs


MIXES = (95, 75, 50, 10)
ROUNDS = 6
TRIALS = (1, 2, 3)
MODES = ("x64", "arm64ec", "batch_1", "batch_4", "batch_16", "batch_64")
BATCH_SIZES = (0, 0, 1, 4, 16, 64)
CAP_KEYS = ("cpu5_cap_kHz", "cpu6_cap_kHz")
PHASES = ("preflight",) + tuple(
    f"{boundary}-{process}"
    for process in ("check", "bench-1", "bench-2", "bench-3")
    for boundary in ("before", "after")
)
ROW = re.compile(r"mix=([0-9]+) round=([0-9]+) mode=([0-9]+) batch=([0-9]+) ns=([0-9]+\.[0-9]{2})")


def verify_thermal(status):
    if status.get("thermal_ok") is not True:
        raise ValueError("Batch run requires explicit successful thermal checks")
    samples = status.get("thermal", ())
    if tuple(entry["phase"] for entry in samples) != PHASES:
        raise ValueError("Missing or out-of-order thermal samples")
    baseline = None
    last_uptime = 0.0
    for entry in samples:
        sample = entry["sample"]
        caps = tuple(sample.get(key, "") for key in CAP_KEYS)
        if sample.get("status") != "0" or not all(
            re.fullmatch(r"[0-9]+", cap) and int(cap) > 0 for cap in caps
        ):
            raise ValueError(f"Invalid thermal sample at {entry['phase']}")
        if baseline is None:
            baseline = caps
        if caps != baseline:
            raise ValueError(f"CPU frequency caps changed at {entry['phase']}")
        uptime = float(sample.get("uptime_s", "nan"))
        if not math.isfinite(uptime) or uptime <= 0 or uptime < last_uptime:
            raise ValueError(f"Invalid uptime at {entry['phase']}")
        last_uptime = uptime


def parse(text, trial, *, packed=False):
    if trial not in TRIALS:
        raise ValueError("Expected trial 1, 2 or 3")
    lines = (line for line in text.splitlines() if line.lstrip().startswith(("mix=", "batch_input=")))
    if packed and next(lines, "") != "batch_input=pack_in_timed_region":
        raise ValueError(f"Trial {trial}: expected timed descriptor packing")
    results = {}
    for mix_index in range(len(MIXES)):
        mix = MIXES[(mix_index + trial - 1) % len(MIXES)]
        timings = [[] for _ in MODES]
        for round_number in range(1, ROUNDS + 1):
            for mode_index in range(len(MODES)):
                mode = (mode_index + round_number + trial - 1) % len(MODES)
                match = ROW.fullmatch(next(lines, ""))
                expected = (mix, round_number, mode, BATCH_SIZES[mode])
                if not match or tuple(map(int, match.groups()[:4])) != expected:
                    raise ValueError(
                        f"Trial {trial}: expected mix {mix}, round {round_number}, "
                        f"mode {mode}, batch {BATCH_SIZES[mode]}"
                    )
                timing = float(match[5])
                if not math.isfinite(timing) or timing <= 0:
                    raise ValueError(f"Trial {trial}: invalid timing for mix {mix}, mode {mode}")
                timings[mode].append(timing)
        results[mix] = tuple(map(median, timings))
    if next(lines, None) is not None:
        raise ValueError(f"Trial {trial}: unexpected extra batch output")
    return results


def summarize(trials):
    measurements = []
    for mix in MIXES:
        samples = [trial[mix] for trial in trials]
        baselines = {
            "x64": [sample[0] for sample in samples],
            "arm64ec": [sample[1] for sample in samples],
            "fastest_single": [min(sample[:2]) for sample in samples],
        }
        modes = {}
        for name, timings in zip(MODES, zip(*samples)):
            modes[name] = {
                "trial_median_ns_per_item": list(timings),
                "median_ns_per_item": median(timings),
                "comparisons": {
                    baseline: {
                        "median_speedup": median(reference / measured
                                                  for reference, measured in zip(references, timings)),
                        "process_wins": sum(measured < reference
                                            for reference, measured in zip(references, timings)),
                    }
                    for baseline, references in baselines.items()
                },
            }
        measurements.append({"target_short_pct": mix, "modes": modes})
    return {"trials": len(trials), "rounds_per_trial": ROUNDS, "measurements": measurements}


def analyze(path, *, packed=False):
    verify_thermal(json.loads((path / "status.json").read_text()))
    outputs = verified_outputs(path)
    report = summarize([parse(text, trial, packed=packed) for trial, text in zip(TRIALS, outputs)])
    if packed:
        report["batch_input"] = "pack_in_timed_region"
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--packed", action="store_true", help="Require timed descriptor packing output")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(analyze(args.directory, packed=args.packed), indent=2, allow_nan=False))
    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
