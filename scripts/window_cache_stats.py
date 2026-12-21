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
With --capture-links, RetiredAdded minus RetiredRemoved estimates retired PMR
payload still owned by live maps. Peaks are lifetime maxima. If independently
sampled counters disagree, repeat the live capture.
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
LINK_OFFSET = 2048
LINK_KEYS = """
Clears EmptyClears NodesAtClear PeakNodesAtClear UsedAdded UsedRemoved
PeakLiveUsed RetiredAdded RetiredRemoved PeakLiveRetired
""".split()
LINK_VALUES = struct.Struct("<" + "Q" * len(LINK_KEYS))


def _base_counts(data, reserved_end):
    if len(data) != 4096 or HEADER.unpack_from(data) != (b"FXCACHE1", 1, len(KEYS)):
        raise ValueError("incomplete or unsupported cache stats page")
    end = HEADER.size + len(KEYS) * ROW.size
    if any(data[end:reserved_end]):
        raise ValueError("unexpected data in reserved region")
    return {key: dict(zip(ORIGINS, row)) for key, row in
            zip(KEYS, ROW.iter_unpack(data[HEADER.size:end]))}


def decode(data):
    return _base_counts(data, 4096)


def decode_page(data):
    """Identify both archive formats, including an interrupted producer's last page."""
    if len(data) != 4096:
        raise ValueError("incomplete cache stats page")
    extension = data[LINK_OFFSET:]
    if not any(extension):
        return {"counters": decode(data), "links": None}
    if HEADER.unpack_from(extension) != (b"FXLINKS1", 1, len(LINK_KEYS)):
        raise ValueError("unsupported BlockLinks extension")
    if any(extension[HEADER.size + LINK_VALUES.size:]):
        raise ValueError("unexpected data after BlockLinks extension")
    counters = _base_counts(data, LINK_OFFSET)
    return {"counters": counters, "links": dict(zip(LINK_KEYS, LINK_VALUES.unpack_from(extension, HEADER.size)))}


def check_counts(row, keys):
    if (not isinstance(row, dict) or row.keys() != set(keys)
            or any(type(n) is not int or not 0 <= n < 2**64 for n in row.values())):
        raise ValueError("invalid counter schema or value")


def live_links(row):
    check_counts(row, LINK_KEYS)
    used = row["UsedAdded"] - row["UsedRemoved"]
    retired = row["RetiredAdded"] - row["RetiredRemoved"]
    nonempty = row["Clears"] - row["EmptyClears"]
    peak_nodes = row["PeakNodesAtClear"]
    # Every nonempty clear has at least one node; at least one attained the peak.
    min_nodes = peak_nodes + max(0, nonempty - 1)
    if (not 0 <= retired <= used <= row["PeakLiveUsed"] <= row["UsedAdded"]
            or not retired <= row["PeakLiveRetired"] <= min(row["RetiredAdded"], row["PeakLiveUsed"])
            or row["RetiredAdded"] > row["UsedAdded"] or row["RetiredRemoved"] > row["UsedRemoved"]
            or row["Clears"] > row["RetiredAdded"] or bool(row["Clears"]) != bool(row["RetiredAdded"])
            or nonempty < 0 or bool(nonempty) != bool(peak_nodes)
            or not min_nodes <= row["NodesAtClear"] <= nonempty * peak_nodes):
        raise ValueError("inconsistent BlockLinks snapshot")
    return {"live_used_bytes": used, "live_retired_payload_bytes_estimate": retired}


def delta(before, after):
    for counters in (before, after):
        if not isinstance(counters, dict) or counters.keys() != set(KEYS):
            raise ValueError("invalid cache counter schema")
        for row in counters.values():
            check_counts(row, ORIGINS)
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


def capture(pid, ticks, device, *, links=False):
    if type(links) is not bool or any(type(x) is not int or x <= 0 for x in (pid, ticks)):
        raise ValueError("Expected a live process and creation tick")
    if __package__:
        from .window_fex import BASE, CACHE_STATS_SHA256, LINK_STATS_SHA256, TARGET
    else:
        from window_fex import BASE, CACHE_STATS_SHA256, LINK_STATS_SHA256, TARGET
    digest = LINK_STATS_SHA256 if links else CACHE_STATS_SHA256
    link_check = ""
    if links:
        link_check = rf"tr '\000' '\n' < /proc/{pid}/environ | grep -qx STRATOS_FEX_LINK_STATS=1 || exit 1"
    raw = device(f"""
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
ps -A -o PID,NAME | awk '$1 == {pid} && /MSFS2024.*FlightSimulator2024[.]exe$/ {{ok=1}} END {{exit !ok}}'
check_process() {{
    test "$(sed 's/^.*) //' /proc/{pid}/stat | awk '{{print $20}}')" = {ticks} || exit 1
}}
check_process
tr '\\000' '\\n' < /proc/{pid}/environ | grep -qx STRATOS_FEX_CACHE_STATS=1
{link_check}
test ! -L {TARGET} && test "$(sha256sum {TARGET} | cut -d' ' -f1)" = {digest} || exit 1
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
    snap = {"pid": pid, "start_ticks": ticks, "inode": int(inode), "uptime_cs": [lo, hi]}
    if not links:
        return snap | {"counters": decode(rest[:4096])}
    page = decode_page(rest[:4096])
    if page["links"] is None:
        raise ValueError("expected BlockLinks extension")
    return snap | page | {"live": live_links(page["links"])}


def compare(a, b):
    base_fields = {"pid", "start_ticks", "inode", "uptime_cs", "counters"}
    if (not isinstance(a, dict) or not isinstance(b, dict) or a.keys() != b.keys()
            or a.keys() not in (base_fields, base_fields | {"links", "live"})):
        raise ValueError("incomplete or mixed snapshot schemas")
    for k in ("pid", "start_ticks", "inode"):
        if type(a[k]) is not int or type(b[k]) is not int or a[k] <= 0 or a[k] != b[k]:
            raise ValueError("Snapshots must belong to one process and file")
    for snap in (a, b):
        if not isinstance(snap["uptime_cs"], (list, tuple)) or len(snap["uptime_cs"]) != 2:
            raise ValueError("Invalid uptime interval")
        lo, hi = snap["uptime_cs"]
        if type(lo) is not int or type(hi) is not int or not 0 <= lo <= hi:
            raise ValueError("Invalid uptime interval")
        if "links" in snap:
            expected = live_links(snap["links"])
            check_counts(snap["live"], expected)
            if snap["live"] != expected:
                raise ValueError("incorrect derived BlockLinks values")
    if a["uptime_cs"][1] >= b["uptime_cs"][0]:
        raise ValueError("Overlapping or reversed snapshots")
    counts = delta(a["counters"], b["counters"])
    if "links" not in a:
        return counts
    first, last = a["links"], b["links"]
    diff = {k: last[k] - first[k] for k in LINK_KEYS}
    nonempty = diff["Clears"] - diff["EmptyClears"]
    peak_nodes = last["PeakNodesAtClear"]
    min_nodes = nonempty + (peak_nodes - 1 if diff["PeakNodesAtClear"] else 0)
    if (min(diff.values()) < 0 or nonempty < 0 or (diff["PeakNodesAtClear"] and not nonempty)
            or not min_nodes <= diff["NodesAtClear"] <= nonempty * peak_nodes
            or diff["Clears"] > diff["RetiredAdded"] or bool(diff["Clears"]) != bool(diff["RetiredAdded"])
            or (diff["PeakLiveUsed"] and last["PeakLiveUsed"] > a["live"]["live_used_bytes"] + diff["UsedAdded"])
            or (diff["PeakLiveRetired"] and last["PeakLiveRetired"] >
                a["live"]["live_retired_payload_bytes_estimate"] + diff["RetiredAdded"])):
        raise ValueError("inconsistent BlockLinks interval")
    return {"counters": counts, "links": {
        "increments": {k: v for k, v in diff.items() if not k.startswith("Peak")},
        "lifetime_peaks_at_end": {k: last[k] for k in LINK_KEYS if k.startswith("Peak")},
        "live_at_end": b["live"],
        "change_in_live": {k: v - a["live"][k] for k, v in b["live"].items()},
    }}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=int, nargs=2, metavar=("PID", "START_TICKS"))
    mode.add_argument("--capture-links", type=int, nargs=2, metavar=("PID", "START_TICKS"))
    mode.add_argument("--delta", type=Path, nargs=2, metavar=("EARLIER_JSON", "LATER_JSON"))
    args = parser.parse_args()
    try:
        if args.capture:
            result = capture(*args.capture, timed_device)
        elif args.capture_links:
            result = capture(*args.capture_links, timed_device, links=True)
        else:
            result = compare(*(json.loads(f.read_text()) for f in args.delta))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"Snapshot unavailable ({type(exc).__name__})\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
