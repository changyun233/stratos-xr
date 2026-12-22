"""Validate StratosDraw stdout and compare equally sized runs."""
import argparse
from dataclasses import dataclass
import math
from pathlib import Path
import re
from statistics import mean, median

ORACLE_FILE = Path(__file__).resolve().parents[1] / "tools/probes/turnip-draw/oracle.txt"
WORKLOAD = {
    "low": "workload=low draws=12 covered_pixels=2073600 overdraw=1.0000",
    "high": "workload=high draws=12 covered_pixels=22995407 overdraw=11.0896",
}
STRATEGIES = ("default", "bandwidth", "prefer_gmem")
HEADER = r"probe=v1 mode=(both|low|high) rounds=([1-9][0-9]{0,2}) frames=([1-9][0-9]{0,2}) warmup=([1-9][0-9]{0,2})"
MS = r"([0-9]+\.[0-9]{4})"
TIMES = f"gpu_mean_ms={MS} gpu_p50_ms={MS} gpu_p95_ms={MS} submit_wait_mean_ms={MS}"


@dataclass(frozen=True)
class Timing:
    gpu: float
    p50: float
    p95: float
    wall: float


@dataclass
class Run:
    metadata: tuple
    rows: dict


def load_oracle():
    values = {}
    for line in ORACLE_FILE.read_text(encoding="ascii").splitlines():
        mode, seed, digest = line.split()
        key = mode, int(seed)
        if key in values or not re.fullmatch("[0-9a-f]{16}", digest):
            raise ValueError("invalid pixel oracle")
        values[key] = digest
    if set(values) != {(mode, seed) for mode in WORKLOAD for seed in range(7)}:
        raise ValueError("incomplete pixel oracle")
    return values


def parse(stdout, oracle):
    lines = iter(stdout.splitlines())

    def expect(pattern):
        line = next(lines, "")
        match = re.fullmatch(pattern, line)
        if not match:
            raise ValueError(f"unexpected or missing output: {line!r}")
        return match.groups()

    mode, rounds, frames, warmup = expect(HEADER)
    rounds, frames, warmup = map(int, (rounds, frames, warmup))
    if rounds > 100 or max(frames, warmup) > 256:
        raise ValueError("parameters exceed probe limits")
    vendor, device = expect(r"adapter=Adreno vendor=([0-9a-f]{4,8}) device=([0-9a-f]{4,8})")
    tier, = expect(r"d3d12_render_pass_tier=([012])")
    rows = {}
    for workload in (WORKLOAD if mode == "both" else (mode,)):
        expect(re.escape(WORKLOAD[workload]))
        rows[workload] = []
        for i in range(rounds):
            digest = oracle[workload, i % 7]
            values = expect(f"round workload={workload} round={i} frames={frames} {TIMES} pixels=2073600 digest={digest}")
            row = Timing(*map(float, values))
            if not all(math.isfinite(float(v)) and float(v) > 0 for v in values) or row.p50 > row.p95:
                raise ValueError("invalid timing or percentiles")
            rows[workload].append(row)
    expect("PASS")
    if next(lines, None) is not None:
        raise ValueError("trailing output after PASS")
    return Run((mode, rounds, frames, warmup, vendor, device, tier), rows)


def read(path, oracle):
    try:
        return parse(path.read_text(encoding="ascii"), oracle)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def comparable(a, b):
    if a.metadata != b.metadata:
        raise ValueError("captures have different workload parameters, reported adapter or tier")


def compare(a, b):
    comparable(a, b)
    for workload in a.rows:
        for key in ("gpu", "wall"):
            first = median(getattr(row, key) for row in a.rows[workload])
            second = median(getattr(row, key) for row in b.rows[workload])
            print(f"workload={workload} metric={key} median_round_mean_A_ms={first:.4f} "
                  f"median_round_mean_B_ms={second:.4f} B_over_A={second/first:.4f}")


def series(directory, oracle):
    cases = {strategy: [read(directory / f"s0-m{strategy}-run{i}/output.txt", oracle)
                        for i in range(1, 5)] for strategy in STRATEGIES}
    baseline = cases["default"][0]
    if baseline.metadata[0] != "both":
        raise ValueError("three-strategy series requires both workloads")
    for runs in cases.values():
        for run in runs:
            comparable(baseline, run)
    for workload in WORKLOAD:
        for strategy, runs in cases.items():
            grouped = [run.rows[workload] for run in runs]
            per_run = ",".join(f"{mean(r.gpu for r in group):.4f}" for group in grouped)
            rows = [r for group in grouped for r in group]
            print(f"workload={workload} strategy={strategy} frames={baseline.metadata[2]*len(rows)} "
                  f"gpu_run_means_ms={per_run} gpu_mean_ms={mean(r.gpu for r in rows):.4f} "
                  f"median_round_p50_ms={median(r.p50 for r in rows):.4f} "
                  f"median_round_p95_ms={median(r.p95 for r in rows):.4f} "
                  f"submit_wait_mean_ms={mean(r.wall for r in rows):.4f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pair = sub.add_parser("compare", help="validate and compare two complete stdout captures")
    pair.add_argument("a", type=Path)
    pair.add_argument("b", type=Path)
    group = sub.add_parser("series", help="validate the twelve captures from the s0 four-run series")
    group.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        oracle = load_oracle()
        if args.command == "compare":
            compare(read(args.a, oracle), read(args.b, oracle))
        else:
            series(args.directory, oracle)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
