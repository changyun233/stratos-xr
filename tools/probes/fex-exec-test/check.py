#!/usr/bin/env python3
"""Verify the complete numeric EXP1 report from our own current-thread PE."""
import argparse
import json
from pathlib import Path
import struct

FORMAT = struct.Struct("<28I")
NAMES = ("magic", "version", "status", "round", "phase", "leaf", "configs",
         "flushes", "calls", "hits", "sum", *(f"mask{i}" for i in range(4)),
         *(f"phase_hits{i}" for i in range(13)))
# Each tuple lists the actual debug exception masks in order of leaf execution.
PHASES = ((), (1,), (1,), (3,), (2,), (2,), (1, 2), (2,), (1,), (2, 1),
          (1,), (1,), ())
ROUNDS = 8
PASSES = 2


def expected():
    masks = [m for group in PHASES for m in group] * (PASSES * ROUNDS)
    increments = [3, 7, 11, 270, 19] * (PASSES * ROUNDS * len(PHASES))
    value = sum(i + delta for i, delta in enumerate(increments, 1))
    return (0x31505845, 2, 0, ROUNDS - 1, len(PHASES) - 1, 5, ROUNDS * len(PHASES),
            3 * ROUNDS, len(increments), len(masks), value, *(masks.count(i) for i in range(4)),
            *(len(group) * ROUNDS * PASSES for group in PHASES))


def verify(data):
    if len(data) != FORMAT.size:
        raise ValueError(f"expected {FORMAT.size} bytes, got {len(data)}")
    fields = dict(zip(NAMES, FORMAT.unpack(data), strict=True))
    if fields["status"]:
        raise ValueError(f"probe reported failure {fields}")
    for (key, value), want in zip(fields.items(), expected(), strict=True):
        if value != want:
            raise ValueError(f"{key}={value}, expected {want}")
    return fields


def self_test():
    good = FORMAT.pack(*expected())
    result = verify(good)
    if (result["calls"], result["hits"], result["sum"]) != (1040, 208, 605800):
        raise ValueError("unexpected fixture arithmetic")
    invalid = [good[:-1], good + b"x"]
    for offset in range(0, len(good), 4):
        changed = bytearray(good)
        changed[offset] ^= 1
        invalid.append(changed)
    for data in invalid:
        try:
            verify(data)
        except ValueError:
            continue
        raise ValueError("unexpected acceptance of altered report")
    print(f"checker self-test passed, {len(invalid)} invalid fixtures rejected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, nargs="?")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    try:
        if args.self_test:
            self_test()
        if args.report:
            with args.report.open("rb") as stream:
                print(json.dumps(verify(stream.read(FORMAT.size + 1))))
        elif not args.self_test:
            parser.error("supply a captured report or --self-test")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
