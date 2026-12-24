"""Read a StratosXR ARM64EC JIT-origin capture or a confirmed live snapshot."""

import argparse
import json
from pathlib import Path
import struct
import sys


_MAGIC = b"STFXORG1"
_HEADER = struct.Struct("<8sII4Q")
_ROW = struct.Struct("<10Q")
_SECTION_SIZE = 4096
_CLOSED = 1 << 63
_CATEGORIES = ("main_exe", "other_image", "unknown")
_FIELDS = ("units", "guest_span_bytes", "host_bytes", "compile_ticks",
           "guarded_execution", "guarded_watch", "single_step", "other_excluded",
           "unguarded_host_bytes", "unguarded_compile_ticks")
_GUARDS = _FIELDS[4:8]


def read_snapshot(data: bytes, *, expected_pid: int | None = None, confirmation: bytes | None = None) -> dict:
    """Validate an exclusive capture file, requiring a second identical live read.

    The active-writer count and monotonic rows make matched idle-writer reads
    usable as cumulative stage snapshots. The caller records the surrounding
    timestamps and decides when to retry a busy snapshot.
    """
    size = _HEADER.size + len(_CATEGORIES) * _ROW.size
    if len(data) != _SECTION_SIZE:
        raise ValueError("Invalid JIT-origin capture length")
    magic, version, size_field, pid, frequency, finalized, gate = _HEADER.unpack_from(data)
    if magic != _MAGIC or version != 1 or size_field != size or any(data[size:]):
        raise ValueError("Invalid JIT-origin format or reserved bytes")
    if not 0 < pid < 1 << 32 or frequency == 0 or (expected_pid is not None and pid != expected_pid):
        raise ValueError("JIT-origin capture PID or timer frequency does not match")
    if finalized == 1:
        if gate != _CLOSED:
            raise ValueError("Final JIT-origin capture has an inconsistent writer gate")
    elif finalized == 0:
        if gate or confirmation != data:
            raise ValueError("Live JIT-origin capture requires two identical idle-writer reads")
    else:
        raise ValueError("Invalid JIT-origin capture state")

    rows = {}
    for index, category in enumerate(_CATEGORIES):
        row = dict(zip(_FIELDS, _ROW.unpack_from(data, _HEADER.size + index * _ROW.size), strict=True))
        if sum(row[field] for field in _GUARDS) > row["units"]:
            raise ValueError("JIT-origin guard counts exceed completed units")
        if (row["units"] == 0 and any(row.values())) or row["host_bytes"] < row["units"]:
            raise ValueError("JIT-origin emission counters are inconsistent")
        guarded_units = sum(row[field] for field in _GUARDS)
        if (row["unguarded_host_bytes"] > row["host_bytes"] or row["unguarded_compile_ticks"] > row["compile_ticks"]
                or (guarded_units == row["units"] and (row["unguarded_host_bytes"] or row["unguarded_compile_ticks"]))):
            raise ValueError("JIT-origin guard-filtered byte or timer totals are inconsistent")
        rows[category] = row

    totals = {field: sum(row[field] for row in rows.values()) for field in _FIELDS}
    main = rows["main_exe"]
    candidate_units = main["units"] - sum(main[field] for field in _GUARDS)
    return {
        "version": version,
        "state": "final" if finalized else "live",
        "wine_pid": pid,
        "frequency_hz": frequency,
        "origins": rows,
        "total": totals,
        "main_candidate_units_upper_bound": candidate_units,
        "main_candidate_host_bytes_upper_bound": main["unguarded_host_bytes"],
        "main_candidate_compile_ticks_upper_bound": main["unguarded_compile_ticks"],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--pid", type=int, help="expected Wine PID")
    parser.add_argument("--confirm", type=Path, help="second independent read of a live capture")
    args = parser.parse_args(argv)
    try:
        report = read_snapshot(args.capture.read_bytes(), expected_pid=args.pid,
                               confirmation=args.confirm.read_bytes() if args.confirm is not None else None)
    except (OSError, ValueError) as error:
        print(f"JIT-origin capture rejected: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
