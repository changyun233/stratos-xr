"""Read an opt-in ARM64EC CompileBlock scope breakdown."""

import argparse
import json
import math
from pathlib import Path
import struct

_HEADER = struct.Struct("<8sII10Q")
_BUCKETS = ("precompile", "invalidation_lock", "lookup", "compile_kept",
            "compile_discarded", "page_protection", "registration", "other")
_RESULTS = ("memory_hit", "disk_hit", "compiled", "raced", "failed")
_COUNTS = struct.Struct(f"<{2 * len(_BUCKETS) + len(_RESULTS)}Q")


def read_scope(raw: bytes, *, expected_pid: int | None = None, confirmation: bytes | None = None):
    size = _HEADER.size + _COUNTS.size
    if len(raw) != 4096:
        raise ValueError("Invalid JIT-scope page size")
    (magic, version, length, pid, hz, final, gate, calls, ticks, attempts, retries,
     period, overflow) = _HEADER.unpack_from(raw)
    if (magic, version, length) != (b"STFXSCP1", 1, size) or any(raw[size:]):
        raise ValueError("Invalid JIT-scope header or reserved bytes")
    if period not in (1, 64) or overflow >> len(_BUCKETS):
        raise ValueError("Invalid JIT-scope sampling or overflow flags")
    if not 0 < pid < 1 << 32 or not 0 < hz < 1 << 32 or (expected_pid is not None and pid != expected_pid):
        raise ValueError("JIT-scope PID or timer frequency does not match")
    if final == 1:
        if gate != 1 << 63:
            raise ValueError("JIT-scope final gate does not match")
    elif final == 0:
        if gate or confirmation != raw:
            raise ValueError("JIT-scope live read requires two identical idle-writer snapshots")
    else:
        raise ValueError("Invalid JIT-scope completion flag")
    values = _COUNTS.unpack_from(raw, _HEADER.size)
    buckets = dict(zip(_BUCKETS, values[:len(_BUCKETS)], strict=True))
    results = dict(zip(_RESULTS, values[len(_BUCKETS):-len(_BUCKETS)], strict=True))
    squares = values[-len(_BUCKETS):]
    if (sum(buckets.values()) != ticks or sum(results.values()) != calls or (not calls and ticks)
            or attempts != results["compiled"] + results["raced"] + results["failed"] + retries
            or retries > attempts):
        raise ValueError("JIT-scope partition totals do not match")
    stats = {}
    for index, (name, value) in enumerate(buckets.items()):
        # Independent Bernoulli approximation for this sampled sum only.
        # Buckets in the same call have correlated sample inclusion.
        overflowed = bool(overflow & (1 << index))
        if not overflowed and (squares[index] < value or (not value and squares[index])):
            raise ValueError("Inconsistent JIT-scope squared ticks")
        error = None
        if period == 1:
            error = 0.0
        elif calls >= 32 and value and not overflowed:
            error = period * math.sqrt((1 - 1 / period) * squares[index]) / hz
        stats[name] = {
            "ticks": value,
            "seconds": value / hz,
            "estimated_seconds": value * period / hz,
            "approximate_standard_error_seconds": error,
            "squared_ticks_overflow": overflowed,
        }
    return {
        "wine_pid": pid,
        "frequency_hz": hz,
        "state": "final" if final else "live",
        "sample_period": period,
        "calls": calls,
        "estimated_calls": calls * period,
        "attempts": attempts,
        "retries": retries,
        "ticks": ticks,
        "seconds": ticks / hz,
        "estimated_seconds": ticks * period / hz,
        "buckets": stats,
        "results": results,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--confirm", type=Path)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(read_scope(args.capture.read_bytes(), expected_pid=args.pid,
                                    confirmation=args.confirm.read_bytes() if args.confirm else None), indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"JIT scope rejected: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
