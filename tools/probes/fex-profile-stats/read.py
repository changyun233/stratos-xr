#!/usr/bin/env python3
"""Read one bounded snapshot of an owned Stratos FEX profile-stats mapping."""

import argparse
import json
import os
from pathlib import Path
import stat
import struct
import sys
import time

FILE_BYTES = 65536
SHM_OFFSET = 4096
CAPACITY = 547
HEADER = struct.Struct("<8s6I7Q12QQ")
STOCK_HEADER = struct.Struct("<BBH48sIII")
SLOT = struct.Struct("<II13Q")
EPOCH_OFFSET = 40
MAGIC = b"STFXPRF1"
CAUSES_OFFSET = 256
CAUSES_HEADER = struct.Struct("<8sII16Q")
CAUSES_MAGIC = b"STFXWHY1"
EXEC_OFFSET = 512
EXEC_HEADER = struct.Struct("<8sII12Q")
EXEC_MAGIC = b"STFXEPX1"
EXEC_COUNTERS = ("partial", "bounds", "link", "caller", "host_code",
                 "page_alignment", "missing_page", "signal_ref", "private_buffer",
                 "orphan_link", "untracked_previous", "link_retry")
EXEC_TIMING_OFFSET = 640
EXEC_TIMING_HEADER = struct.Struct("<8sII24Q")
EXEC_TIMING_MAGIC = b"STFXTMX1"
EXEC_TIMING_BUCKETS = ("retained", "fallback")
EXEC_TIMING_COUNTERS = (
    "attempts", "blocks_validated", "blocks_classified", "links_validated", "links_delinked", "keys_erased",
    "prepare_ticks", "lock_wait_ticks", "validate_erase_ticks", "clear_local_or_full_ticks", "unlock_ticks", "callret_ticks",
)
CAUSES_COUNTERS = (
    "lookup", "skipped_exec", "skipped_watch", "debug_enter", "debug_leave", "debug_change",
    "private_alloc", "shared_alloc", "private_bytes", "full_flush", "ir_success",
    "guest_instructions", "one_instruction", "code_bytes", "private_full", "other_flush",
)
COUNTERS = (
    "jit_ticks", "signal_ticks", "sigbus", "smc", "float_fallback",
    "cache_miss", "cache_read_lock_ticks", "cache_write_lock_ticks", "jit_attempt",
    "disk_hit", "disk_miss", "disk_lookup_ticks",
)


def decode(data, expected_pid=None):
    if len(data) != FILE_BYTES:
        raise ValueError("Unexpected profile length")
    (magic, version, hbytes, filebytes, offset, pid, slots, hz, epoch, started, retired, dropped, live, peak,
     *rest) = HEADER.unpack_from(data)
    retired_values, reserved = rest[:-1], rest[-1]
    if (magic, version, hbytes, filebytes, offset, slots, reserved) != (MAGIC, 1, HEADER.size, FILE_BYTES, SHM_OFFSET, CAPACITY, 0):
        raise ValueError("Unrecognized private header")
    if not pid or (expected_pid is not None and pid != expected_pid) or not 0 < hz <= 0xFFFFFFFF:
        raise ValueError("Unexpected PID or counter frequency")
    if epoch % 2 or retired > started or started - retired != live or not live <= peak <= min(CAPACITY, started):
        raise ValueError("Inconsistent thread totals")
    if epoch != 2 * (started + retired + dropped):
        raise ValueError("Inconsistent thread epoch")
    ver, app, slot_size, _, head, limit, pad = STOCK_HEADER.unpack_from(data, SHM_OFFSET)
    if (ver, app, slot_size, limit, pad) != (2, 2, SLOT.size, FILE_BYTES - SHM_OFFSET, 0):
        raise ValueError("Unrecognized FEX stats header")

    threads = []
    tids = set()
    covered = set()
    while head:
        index, remainder = divmod(head - STOCK_HEADER.size, SLOT.size)
        if remainder or not 0 <= index < CAPACITY or head in covered or len(covered) >= live:
            raise ValueError("Out-of-range or cyclic slot list")
        covered.add(head)
        head, tid, *values = SLOT.unpack_from(data, SHM_OFFSET + head)
        if not tid or tid in tids or values[-1]:
            raise ValueError("Invalid live slot")
        tids.add(tid)
        threads.append({"tid": tid, **dict(zip(COUNTERS, values[:-1], strict=True))})
    if len(threads) != live:
        raise ValueError("Incomplete live slot list")

    retired_counters = dict(zip(COUNTERS, retired_values, strict=True))
    totals = {name: retired_counters[name] + sum(thread[name] for thread in threads) for name in COUNTERS}
    result = {
        "version": version, "pid": pid, "counter_hz": hz, "epoch": epoch,
        "capacity": slots, "started": started, "retired": retired, "dropped": dropped, "live": live, "peak_live": peak,
        "retired_totals": retired_counters, "totals": totals, "threads": sorted(threads, key=lambda item: item["tid"]),
    }
    causes = data[CAUSES_OFFSET:CAUSES_OFFSET + CAUSES_HEADER.size]
    if any(causes):
        cause_magic, cause_version, cause_bytes, *values = CAUSES_HEADER.unpack(causes)
        if (cause_magic, cause_version, cause_bytes) != (CAUSES_MAGIC, 1, CAUSES_HEADER.size):
            raise ValueError("Unrecognized profile causes extension")
        # Each counter is cumulative, but the fields are sampled independently.
        result["causes"] = dict(zip(CAUSES_COUNTERS, values, strict=True))
    decisions = data[EXEC_OFFSET:EXEC_OFFSET + EXEC_HEADER.size]
    if any(decisions):
        magic, version, size, *values = EXEC_HEADER.unpack(decisions)
        if "causes" not in result or (magic, version, size) != (EXEC_MAGIC, 1, EXEC_HEADER.size):
            raise ValueError("Unrecognized private cache extension")
        result["exec_pages"] = dict(zip(EXEC_COUNTERS, values, strict=True))
    timing = data[EXEC_TIMING_OFFSET:EXEC_TIMING_OFFSET + EXEC_TIMING_HEADER.size]
    if any(timing):
        magic, version, size, *values = EXEC_TIMING_HEADER.unpack(timing)
        if "exec_pages" not in result or (magic, version, size) != (EXEC_TIMING_MAGIC, 1, EXEC_TIMING_HEADER.size):
            raise ValueError("Unrecognized exec_timing extension")
        width = len(EXEC_TIMING_COUNTERS)
        result["exec_timing"] = {
            bucket: dict(zip(EXEC_TIMING_COUNTERS, values[index * width:(index + 1) * width], strict=True))
            for index, bucket in enumerate(EXEC_TIMING_BUCKETS)
        }
    return result


def read(path, expected_pid=None):
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        sb = os.fstat(fd)
        if not stat.S_ISREG(sb.st_mode) or sb.st_size != FILE_BYTES:
            raise ValueError("Expected a private 64 KiB regular file")
        for _ in range(8):
            start = os.pread(fd, 8, EPOCH_OFFSET)
            data = os.pread(fd, FILE_BYTES, 0)
            end = os.pread(fd, 8, EPOCH_OFFSET)
            if (len(start) == 8 and len(data) == FILE_BYTES and data[:8] == MAGIC
                    and not start[0] & 1 and start == end == data[EPOCH_OFFSET:EPOCH_OFFSET + 8]):
                return decode(data, expected_pid)
            time.sleep(0.01)
        raise ValueError("Profile is uninitialized or thread membership is changing")
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="Private output mapping")
    parser.add_argument("--pid", type=int, help="Expected Wine Windows PID")
    args = parser.parse_args()
    if args.pid is not None and not 0 < args.pid <= 0xFFFFFFFF:
        parser.error("--pid must be a positive 32-bit Windows PID")
    try:
        print(json.dumps(read(args.path, args.pid), indent=2))
    except (OSError, ValueError) as error:
        detail = str(error) if isinstance(error, ValueError) else error.strerror
        print(f"Cannot read profile ({detail})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
