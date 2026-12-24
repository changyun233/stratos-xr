#!/usr/bin/env python3
"""Validate three device sweeps and report measured batch sizes, without extrapolating."""
import argparse
import json
import math
from pathlib import Path
import re
from statistics import median

LENGTHS = (0, 1, 4, 8, 16, 24, 32, 48, 64, 80, 96, 112, 128, 160, 192, 256,
           384, 512, 768, 1024, 2048, 4096)
RAW = re.compile(r"length=(\d+) round=(\d+) x64_ns=([\d.]+) arm64ec_ns=([\d.]+) checksum=([a-f0-9]{16})")
SUMMARY = re.compile(r"length=(\d+) median_x64_ns=([\d.]+) median_arm64ec_ns=([\d.]+) delta_ns=(-?[\d.]+)")


def order(trial):
    if trial == 1:
        return LENGTHS
    if trial == 2:
        return LENGTHS[::-1]
    if trial == 3:
        return tuple(LENGTHS[(7 * i + 3) % len(LENGTHS)] for i in range(len(LENGTHS)))
    raise ValueError("Expected trials 1, 2 and 3")


def parse(text, trial):
    # Bionic evshim also logs to the process stdout.
    lines = (line for line in text.splitlines() if line.startswith("length="))
    results = {}
    for length in order(trial):
        pairs = []
        checksums = set()
        for index in range(1, 9):
            m = RAW.fullmatch(next(lines, ""))
            if not m or (int(m[1]), int(m[2])) != (length, index):
                raise ValueError(f"Trial {trial}: expected length {length}, round {index}")
            pair = (float(m[3]), float(m[4]))
            if not all(math.isfinite(v) and v > 0 for v in pair):
                raise ValueError("Invalid timer value")
            pairs.append(pair)
            checksums.add(m[5])
        if len(checksums) != 1:
            raise ValueError("Results differ between rounds")
        m = SUMMARY.fullmatch(next(lines, ""))
        if not m or int(m[1]) != length:
            raise ValueError(f"Missing summary for length {length}")
        x, ec, delta = map(float, m.groups()[1:])
        # Input rows and summaries were rounded independently to 0.01 ns.
        if not all(abs(a - b) <= 0.011 for a, b in
                   zip((x, ec, delta), (*map(median, zip(*pairs)), ec - x))):
            raise ValueError("Inconsistent timer summary")
        results[length] = (x, ec, sum(b < a for a, b in pairs), checksums.pop())
    if next(lines, None) is not None:
        raise ValueError("Unexpected extra benchmark output")
    return results


def summarize(trials):
    if len(trials) != 3:
        raise ValueError("Require three complete trials")
    rows = []
    for length in LENGTHS:
        x, ec, wins, checksums = zip(*(trial[length] for trial in trials))
        if len(set(checksums)) != 1:
            raise ValueError(f"Results differ between trials at length {length}")
        ratios = [a / b for a, b in zip(x, ec)]
        rows.append(dict(length=length, x64_ns=median(x), arm64ec_ns=median(ec),
                         trial_speedups=[round(r, 3) for r in ratios],
                         arm64ec_wins=list(wins), median_speedup=round(median(ratios), 3),
                         consistent=min(ratios) >= 1.10 and min(wins) >= 6))
    # A single lucky size is insufficient. Require every larger tested size too.
    threshold = None
    for row in reversed(rows):
        if not row["consistent"] or not row["length"]:
            break
        threshold = row["length"]
    return {"first_consistent_tested_size": threshold, "measurements": rows}


def verified_outputs(path):
    status = json.loads((path / "status.json").read_text())
    if status.get("thermal_ok", True) is not True:
        raise ValueError("Thermal checks failed or incomplete")
    expected = ["check", "bench-1", "bench-2", "bench-3"]
    if (status["wine_idle"] is not True or status["cleanup"] is not True or
            [(item["name"], item["exit_code"], item["adb_exit_code"]) for item in status["programs"]] !=
            [(name, 0, 0) for name in expected]):
        raise ValueError("Incomplete program exits or cleanup")
    if "Matched 1024" not in (path / "check.stdout").read_text():
        raise ValueError("Missing correctness check")
    return [(path / f"bench-{i}.stdout").read_text() for i in (1, 2, 3)]


def analyze(path):
    return summarize([parse(text, i) for i, text in enumerate(verified_outputs(path), 1)])


def parse_policy(text, trial, threshold):
    lines = (line for line in text.splitlines() if line.startswith("mix="))
    mixes = (95, 75, 50, 10)
    results = {}
    for j in range(4):
        mix = mixes[(j + trial - 1) % 4]
        rows, sums = [], set()
        for index in range(1, 10):
            match = re.fullmatch(
                rf"mix={mix} round={index} x64_ns=([0-9.]+) arm64ec_ns=([0-9.]+) "
                r"hybrid_ns=([0-9.]+) checksum=([a-f0-9]{16})", next(lines, ""))
            if not match:
                raise ValueError(f"Missing policy row {index} for mix {mix}")
            rows.append(tuple(map(float, match.groups()[:3])))
            sums.add(match[4])
        summary = re.fullmatch(
            rf"mix={mix} short_calls=(\d+) threshold={threshold} median_x64_ns=([0-9.]+) "
            r"median_arm64ec_ns=([0-9.]+) median_hybrid_ns=([0-9.]+)", next(lines, ""))
        if not summary or int(summary[1]) > 4096 or len(sums) != 1:
            raise ValueError("Unexpected policy summary or checksum")
        times = tuple(map(median, zip(*rows)))
        if (any(not math.isfinite(t) or t <= 0 for row in rows for t in row)
                or times != tuple(map(float, summary.groups()[1:]))):
            raise ValueError("Inconsistent policy time")
        results[mix] = times
    if next(lines, None) is not None:
        raise ValueError("Unexpected extra policy output")
    return results


def policy_report(path, threshold):
    trials = [parse_policy(text, i, threshold) for i, text in enumerate(verified_outputs(path), 1)]
    result = []
    for mix in (95, 75, 50, 10):
        samples = [trial[mix] for trial in trials]
        x, ec, hybrid = map(median, zip(*samples))
        result.append(dict(short_pct=mix, x64_ns=x, arm64ec_ns=ec, hybrid_ns=hybrid,
                           hybrid_vs_x64=round(x / hybrid, 3),
                           saving_vs_best_fixed_pct=round(100 * (1 - hybrid / min(x, ec)), 2),
                           hybrid_wins=sum(c < min(a, b) for a, b, c in samples)))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--policy", type=Path, help="Separate three-trial mixed-length directory")
    args = parser.parse_args()
    try:
        report = analyze(args.directory)
        if args.policy:
            report["mixed"] = policy_report(args.policy, report["first_consistent_tested_size"])
        print(json.dumps(report, indent=2))
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
