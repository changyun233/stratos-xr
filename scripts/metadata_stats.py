#!/usr/bin/env python3
"""Read a completed public fixture's aggregate Bionic call counters."""
import argparse
import struct
from pathlib import Path

OPERATIONS = ("stat", "lstat", "fstat", "fstatat", "fstatfs", "access",
              "opendir", "fdopendir", "readdir", "closedir")


def rows(data):
    if len(data) != 968 or struct.unpack_from("<II", data) != (0x3153464D, 0):
        raise ValueError("Invalid or active fixture statistics")
    counters = struct.iter_unpack("<QQQQ", data[8:])
    for phase in ("exact", "mixed", "absent"):
        total = 0
        for name in OPERATIONS:
            calls, nulls, samples, sample_ns = next(counters)
            if samples > (calls + 63) // 64 or nulls > calls:
                raise ValueError("Inconsistent counters")
            total += calls
            yield phase, name, calls, nulls, samples, sample_ns
        if not total:
            raise ValueError(f"No calls observed during {phase}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stats", type=Path)
    args = parser.parse_args()
    result = list(rows(args.stats.read_bytes()))
    print("phase,api,calls,negative_or_null,timed_calls,total_sample_ns")
    for row in result:
        print(*row, sep=",")
