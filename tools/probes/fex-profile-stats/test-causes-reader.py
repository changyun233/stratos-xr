#!/usr/bin/env python3
import json
from pathlib import Path
import struct
import subprocess
import sys

import read as profile

sample = Path(sys.argv[1])
data = sample.read_bytes()
assert struct.unpack_from("<8sII16Q", data, 256) == (
    b"STFXWHY1", 1, 144, 20011, 13, 17, 2, 3, 5, 2, 7, 48, 3, 3, 9, 1, 640, 1, 14)
expected = {
    "lookup": 20011, "skipped_exec": 13, "skipped_watch": 17,
    "debug_enter": 2, "debug_leave": 3, "debug_change": 5,
    "private_alloc": 2, "shared_alloc": 7, "private_bytes": 48,
    "full_flush": 3, "ir_success": 3, "guest_instructions": 9,
    "one_instruction": 1, "code_bytes": 640, "private_full": 1, "other_flush": 14,
}
baseline = profile.read(sample, 834)
assert baseline["causes"] == expected
assert baseline["retired"] == 1 and baseline["retired_totals"]["jit_attempt"] == 9
cli = Path(__file__).with_name("read.py")
assert json.loads(subprocess.check_output([sys.executable, "-B", cli, sample, "--pid", "834"])) == baseline


def reject(fn, *args):
    try:
        fn(*args)
    except (OSError, ValueError):
        return
    raise AssertionError("Reader accepted invalid data")


reject(profile.decode, data, 835)
reject(profile.decode, data[:-1])
legacy = bytearray(data)
legacy[256:400] = bytes(144)
assert profile.decode(legacy) == {key: value for key, value in baseline.items() if key != "causes"}
for offset, value in ((264, 2), (268, 8)):
    broken = bytearray(data)
    struct.pack_into("<I", broken, offset, value)
    reject(profile.decode, broken)
alias = sample.with_name("alias.bin")
alias.symlink_to(sample)
reject(profile.read, alias)
print("Causes extension wire order, original reader compatibility, and rejection paths passed.")
