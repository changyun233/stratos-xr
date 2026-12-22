#!/usr/bin/env python3
from pathlib import Path
import struct
import sys

from read import CAPACITY, EPOCH_OFFSET, SHM_OFFSET, decode, read


folder = Path(sys.argv[1])
partial_file = folder / "partial.bin"
partial = read(partial_file, 834)
assert partial["counter_hz"] == 19_200_000
assert (partial["started"], partial["retired"], partial["dropped"], partial["live"], partial["peak_live"]) == (5, 3, 1, 2, 4)
assert [thread["tid"] for thread in partial["threads"]] == [12, 13]
assert partial["totals"]["jit_ticks"] == (11 + 12 + 13 + 14 + 15) * 100
assert partial["retired_totals"]["disk_lookup_ticks"] == (11 + 14 + 15) * 100 + 11 * 3
final = read(folder / "final.bin", 834)
assert final["live"] == 0 and final["threads"] == []
assert final["retired"] == CAPACITY + 3 and final["started"] == final["retired"]
assert final["peak_live"] == CAPACITY and final["dropped"] == 2
assert final["retired_totals"] == final["totals"]
assert final["totals"]["jit_ticks"] == partial["totals"]["jit_ticks"] + sum(range(1000, 1000 + CAPACITY - 2)) * 100


def reject(function, *args):
    try:
        function(*args)
    except (OSError, ValueError):
        return
    raise AssertionError("Reader accepted invalid data")


original = partial_file.read_bytes()
reject(decode, original[:-1])
reject(decode, original, 835)
reject(decode, b"wrong!!!" + original[8:])
for offset, fmt, value in [(8, "I", 99), (32, "Q", 0), (EPOCH_OFFSET, "Q", 1), (72, "Q", 548),
                           (SHM_OFFSET, "B", 1), (SHM_OFFSET + 52, "I", 63), (SHM_OFFSET + 52, "I", 65600)]:
    broken = bytearray(original)
    struct.pack_into("<" + fmt, broken, offset, value)
    reject(decode, broken)
broken = bytearray(original)
head = struct.unpack_from("<I", broken, SHM_OFFSET + 52)[0]
struct.pack_into("<I", broken, SHM_OFFSET + head, head)
reject(decode, broken)
alias = folder / "alias.bin"
alias.symlink_to(partial_file)
reject(read, alias)
print("Accepted live and retired samples. Rejected truncated, wrong-PID, cyclic, out-of-range and symlink inputs.")
