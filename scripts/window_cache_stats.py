#!/usr/bin/env python3
"""Read aggregate FEX counters in an opt-in PICO launch.

A live read samples independent counters, including the asynchronous writer.
Counts may include work still in progress.
MemoryHit covers any successful FindBlock on the slow path before origin was
queried. File means a known file-backed region with a file base. LookupHit
precedes installation. JitCompleted counts final published JIT outputs;
PostIRRace counts a compile request satisfied by a peer after IR work.
UnbackedCandidate, RangeTooShortCandidate and MismatchedCandidate count candidate
visits. Other lookup rejection reasons count once per lookup.
DuplicateUnbacked is a subset of StoreDuplicate. Write* failures can
also count a database metadata write. Writer* only counts finished store tasks.
"""
import argparse
import json
from pathlib import Path
import re
import shlex
import struct
import subprocess

KEYS = """
CompileRequest MemoryHit CacheCandidate Lookup DiskDisabled OtherIneligible
PrefixRejected RangeRejected IndexAbsent CandidateExhausted UnbackedCandidate RangeTooShortCandidate MismatchedCandidate
BlobReadFailed BlobRejected RelocationFailed LookupHit CacheSkipped
ValidationRecompile InstallFailed HitInstalled JitAttempt JitCompleted
PostIRRace CompileFailed RecompileRetry SingleStepRequest StoreAttempt
StoreDisabled NoDecodedBlock StoreRelocationRejected StoreSubblockRejected
StoreBucketFull StoreDuplicate DuplicateUnbacked StoreQueued
WriterSkippedFull WriterCommitted WriterFailed WriteReadOnly WriteFull
WriteLockFailed WriteDataFailed WriteIndexFailed
""".split()
ORIGINS = ("unclassified", "file", "other")
HEADER = struct.Struct("<8sII")
ROW = struct.Struct("<QQQ")


def decode(data):
    if len(data) != 4096 or HEADER.unpack_from(data) != (b"FXCACHE1", 1, len(KEYS)):
        raise ValueError("incomplete or unsupported cache stats page")
    end = HEADER.size + len(KEYS) * ROW.size
    if any(data[end:]):
        raise ValueError("unexpected data in reserved region")
    return {key: dict(zip(ORIGINS, row)) for key, row in
            zip(KEYS, ROW.iter_unpack(data[HEADER.size:end]))}


def delta(before, after):
    result = {key: {col: after[key][col] - before[key][col] for col in ORIGINS} for key in KEYS}
    if any(value < 0 for row in result.values() for value in row.values()):
        raise ValueError("counters decreased; verify snapshot order and process")
    return result


def timed_device(command):
    # Only adb shell can read the PICO uptime. The app UID alone reads its page.
    if __package__:
        from .window_pages import APP, CHECK
    else:
        from window_pages import APP, CHECK
    reader = shlex.join(["run-as", APP, "sh", "-ec", CHECK + command])
    clock = "cut -d' ' -f1 /proc/uptime"
    raw = subprocess.check_output(["adb", "shell", "-T", f"{clock} && {reader} && {clock}"], timeout=20)
    start, inode, rest = raw.split(b"\n", 2)
    return inode + b" " + start + b"\n" + rest


def capture(pid, ticks, device):
    if any(type(x) is not int or x <= 0 for x in (pid, ticks)):
        raise ValueError("Expected a live process and creation tick")
    if __package__:
        from .window_fex import BASE, CACHE_STATS_SHA256, TARGET
    else:
        from window_fex import BASE, CACHE_STATS_SHA256, TARGET
    raw = device(f"""
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
ps -A -o PID,NAME | awk '$1 == {pid} && /MSFS2024.*FlightSimulator2024[.]exe$/ {{ok=1}} END {{exit !ok}}'
check_process() {{
    test "$(sed 's/^.*) //' /proc/{pid}/stat | awk '{{print $20}}')" = {ticks} || exit 1
}}
check_process
tr '\\000' '\\n' < /proc/{pid}/environ | grep -qx STRATOS_FEX_CACHE_STATS=1
test ! -L {TARGET} && test "$(sha256sum {TARGET} | cut -d' ' -f1)" = {CACHE_STATS_SHA256} || exit 1
page={BASE}/window-cache-stats-v1.bin
test -f "$page" && test ! -L "$page" || exit 1
exec 3< "$page"
fd=/proc/$$/fd/3
test "$(stat -Lc %s "$fd")" = 4096
inode=$(stat -Lc %i "$fd")
awk -v ino="$inode" '$5==ino && $2=="rw-s" && $6~/\\/window-cache-stats-v1[.]bin$/ {{ok=1}} END{{exit !ok}}' /proc/{pid}/maps
echo "$inode"
cat <&3
check_process
test "$(stat -c %i "$page")" = "$inode"
""")
    first, rest = raw.split(b"\n", 1)
    inode, start = first.split()
    end = rest[4096:].strip()
    if (not re.fullmatch(rb"[1-9][0-9]*", inode)
            or any(not re.fullmatch(rb"[0-9]+[.][0-9]{2}", t) for t in (start, end))):
        raise ValueError("Invalid file or uptime")
    lo, hi = (int(t.replace(b".", b"")) for t in (start, end))
    if hi < lo:
        raise ValueError("Non-monotonic observation")
    return {"pid": pid, "start_ticks": ticks, "inode": int(inode), "uptime_cs": [lo, hi],
            "counters": decode(rest[:4096])}


def compare(a, b):
    for k in ("pid", "start_ticks", "inode"):
        if type(a[k]) is not int or type(b[k]) is not int or a[k] <= 0 or a[k] != b[k]:
            raise ValueError("Snapshots must belong to one process and file")
    for snap in (a, b):
        lo, hi = snap["uptime_cs"]
        if type(lo) is not int or type(hi) is not int or not 0 <= lo <= hi:
            raise ValueError("Invalid uptime interval")
        for k in KEYS:
            for origin in ORIGINS:
                n = snap["counters"][k][origin]
                if type(n) is not int or not 0 <= n < 2**64:
                    raise ValueError("Invalid counter")
    if a["uptime_cs"][1] >= b["uptime_cs"][0]:
        raise ValueError("Overlapping or reversed snapshots")
    return delta(a["counters"], b["counters"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=int, nargs=2, metavar=("PID", "START_TICKS"))
    mode.add_argument("--delta", type=Path, nargs=2, metavar=("EARLIER_JSON", "LATER_JSON"))
    args = parser.parse_args()
    try:
        if args.capture:
            result = capture(*args.capture, timed_device)
        else:
            result = compare(*(json.loads(f.read_text()) for f in args.delta))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"Snapshot unavailable ({type(exc).__name__})\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
