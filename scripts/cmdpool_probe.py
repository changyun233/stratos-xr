#!/usr/bin/env python3
"""Check D3D12 probe readbacks and the matching vkd3d command-pool logs."""
import argparse
import csv
from dataclasses import dataclass
from functools import lru_cache
import json
import re
from pathlib import Path
from statistics import median


HEADER = (
    "phase,step,lists,copies_per_list,verified_bytes,fence_submitted,fence_observed,fill_ns,record_ns,"
    "submit_ns,wait_ns,release_ns,reset_ns,verify_ns,word_sum"
).split(",")
EVENT = re.compile(r"Window command pool trim: retained=(\d+) freed=(\d+) pending=(\d+) untouched=(\d+)\.")
WORD_MASK = (1 << 32) - 1
WORD_STEP = 0x9E3779B9
BATCH_STEP = 0x85EBCA6B


@dataclass(frozen=True)
class Evidence:
    summary: dict
    word_sums: tuple[int, ...]


@lru_cache(maxsize=96)
def expected_word_sum(fence, words):
    """Apply the same uint32_t wraparound before the xor as the C probe."""
    value = fence * BATCH_STEP & WORD_MASK
    total = 0
    for _ in range(words):
        total += value ^ (value >> 16)
        value = (value + WORD_STEP) & WORD_MASK
    return total


def check(report, driver_log):
    lines = report.splitlines()
    if len(lines) < 4 or not lines[0].startswith("# cmdpool-probe-v1,"):
        raise ValueError("missing or unsupported probe report")
    meta = dict(item.split("=", 1) for item in lines[0].split(",")[1:])
    required = {"pid", "requested_trim", "witness", "churn", "vendor", "device", "qpc_hz", "init_ns"}
    if meta.keys() != required or any(meta[key] not in ("0", "1") for key in ("requested_trim", "witness", "churn")):
        raise ValueError("invalid probe metadata")
    vendor, device = (meta[key] for key in ("vendor", "device"))
    if not all(re.fullmatch(r"[0-9a-f]{4,8}", entry) for entry in (vendor, device)):
        raise ValueError("invalid adapter identifiers")
    turn_on, witness, churn = (meta[key] == "1" for key in ("requested_trim", "witness", "churn"))
    lows, repeats = (3, 10) if churn else (6, 1)
    expected = []
    for step in range((lows + 1) * repeats + 1):
        phase = "low" if step % (lows + 1) else "reburst" if step else "burst"
        expected.append((phase, step, 4 if phase == "low" else 96, 64))
        if witness:
            expected.append(("witness", step, 1, 1))
    if lines[-1] != f"# ok,batches={len(expected)}":
        raise ValueError("probe did not complete the expected batches")
    rows = csv.reader(lines[1:-1])
    if next(rows) != HEADER:
        raise ValueError("unexpected CSV columns")
    timings = {}
    total_bytes = 0
    word_sums = []
    for fence, (schedule, row) in enumerate(zip(expected, rows, strict=True), 1):
        if len(row) != len(HEADER) or any(not value.isascii() or not value.isdecimal() for value in row[1:]):
            raise ValueError(f"bad CSV fields at fence {fence}")
        phase = row[0]
        step, lists, copies, copied, submit, observed, *measurements = map(int, row[1:])
        if (phase, step, lists, copies) != schedule or submit != fence or observed != fence:
            raise ValueError(f"bad phase or fence sequence at fence {fence}")
        if copied != lists * copies * 4096:
            raise ValueError(f"incorrect readback size at fence {fence}")
        recorded_sum = measurements[-1]
        reference_sum = expected_word_sum(fence, copied // 4)
        if recorded_sum != reference_sum:
            raise ValueError(f"readback word_sum mismatch at fence {fence} ({phase} {step}): "
                             f"expected {reference_sum}, found {recorded_sum}")
        word_sums.append(recorded_sum)
        total_bytes += copied
        timings.setdefault(phase, []).append(dict(zip(HEADER[7:-1], measurements[:-1], strict=True)))
    if "vkd3d-proton - build:" not in driver_log:
        raise ValueError("dedicated vkd3d INFO log is missing or incomplete")
    errors = (
        "pending command lists awaiting execution from command allocator",
        "Resetting command pool failed",
        "Failed to wait for Vulkan timeline semaphore",
        "Failed to enqueue timeline semaphore",
        "Failed to submit queue(s)",
    )
    if any(fragment in driver_log for fragment in errors):
        raise ValueError("driver log indicates an unsuccessful submission, completion, or native Reset")
    enabled = driver_log.count("Window command pool trim enabled.")
    events = [tuple(map(int, item)) for item in EVENT.findall(driver_log)]
    if enabled != int(turn_on):
        raise ValueError(f"expected {int(turn_on)} trim enable markers, found {enabled}")
    if driver_log.count("Window command pool trim:") != len(events):
        raise ValueError("malformed or truncated trim marker")
    expected_events = [(16, 80, 4, 92)] * (repeats if turn_on else 0)
    if events != expected_events:
        raise ValueError(f"unexpected trim events (retained, freed, pending, untouched): {events}")
    return Evidence({
        "requested_trim": turn_on, "witness": witness, "churn": churn, "verified_batches": len(expected),
        "verified_bytes": total_bytes, "trim_calls": len(events), "freed_handles": sum(event[1] for event in events),
        "adapter": {"vendor": vendor, "device": device},
        "phase_timings": {
            phase: {key: {"median": median(row[key] for row in items), "max": max(row[key] for row in items)}
                    for key in ("record_ns", "wait_ns", "release_ns", "reset_ns", "verify_ns")}
            for phase, items in timings.items()
        },
    }, tuple(word_sums))


def compare(baseline, candidate):
    before, after = baseline.summary, candidate.summary
    if before["requested_trim"] or not after["requested_trim"]:
        raise ValueError("comparison requires a trim-off baseline followed by a trim-on candidate")
    if any(before[key] != after[key] for key in ("adapter", "witness", "churn")):
        raise ValueError("comparison requires matching adapter identifiers, witness mode, and churn mode")
    if baseline.word_sums != candidate.word_sums:
        raise ValueError("comparison contains different per-batch readback word sums")
    return {
        "matched_readback_batches": len(baseline.word_sums),
        "matched_readback_bytes": before["verified_bytes"],
        "baseline": before,
        "candidate": after,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("vkd3d_log", type=Path)
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("CANDIDATE_REPORT", "CANDIDATE_VKD3D_LOG"),
                        help="compare the trim-off run with this trim-on report and dedicated log")
    args = parser.parse_args()
    try:
        baseline = check(args.report.read_text(encoding="ascii"), args.vkd3d_log.read_text(errors="replace"))
        result = baseline.summary
        if args.compare:
            report, log = args.compare
            candidate = check(report.read_text(encoding="ascii"), log.read_text(errors="replace"))
            result = compare(baseline, candidate)
    except (ValueError, OSError) as error:
        parser.exit(1, f"cmdpool-probe: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
