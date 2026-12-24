#!/usr/bin/env python3
"""Save periodic numeric memory observations for one verified PICO game run."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

if __package__:
    from . import boot_compare, boot_stages, pico_boot, window_pressure
else:
    import boot_compare
    import boot_stages
    import pico_boot
    import window_pressure

LOCAL_BUILD = Path(__file__).resolve().parents[1] / "build"
FIELDS = ("minor_faults", "major_faults", "main_running_ns", "main_ready_ns", "vm_swap_kib",
          "mem_available_kib", "swap_in_pages", "swap_out_pages", "memory_psi_some_us", "memory_psi_full_us")


def run_key(record):
    identity = (record["clock"], *boot_stages.identity(record))
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode("ascii")).hexdigest()

# /proc/PID/stat is process-wide. /proc/PID/schedstat describes the main thread.
STAT_FIELDS = r"""
stat_fields() {
    test -d "/proc/$1" || return 3
    stat=$(sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null) || {
        test -d "/proc/$1" && return 4
        return 3
    }
    printf '%s\n' "$stat" | awk -v expected="$2" '
        BEGIN { status=4 }
        $20 ~ /^[0-9]+$/ {
            if ($20 != expected || $1 ~ /^[ZXx]$/) { status=3; exit }
            if ($8 ~ /^[0-9]+$/ && $10 ~ /^[0-9]+$/) {
                print $8, $10
                status=0
                exit
            }
        }
        END { exit status }'
}
"""
GAME_READ = STAT_FIELDS + r"""
fields=$(stat_fields "$1" "$2") || exit "$?"
test -f "$3" && test ! -L "$3" || exit 4
test "$(awk '$1=="2537590" {print $2; exit}' "$3")" = "$4" || exit 4
sched=$(awk 'NR == 1 && NF >= 2 { print $1, $2; exit }' "/proc/$1/schedstat" 2>/dev/null)
swap=$(awk '$1 == "VmSwap:" {print $2; exit}' "/proc/$1/status" 2>/dev/null)
stat_fields "$1" "$2" >/dev/null || exit "$?"
printf '%s %s %s\n' "$fields" "${sched:-- -}" "${swap:--}"
"""
ROLLUP_READ = STAT_FIELDS + r"""
stat_fields "$1" "$2" >/dev/null || exit "$?"
memory=$(awk '$1=="Pss:" && $2 ~ /^[0-9]+$/{p=$2} $1=="SwapPss:" && $2 ~ /^[0-9]+$/{s=$2}
    END { print (p==""?"-":p), (s==""?"-":s) }' "/proc/$1/smaps_rollup" 2>/dev/null) || memory='- -'
stat_fields "$1" "$2" >/dev/null || exit "$?"
printf '%s\n' "$memory"
"""


def stream_command(pid, ticks, build_id, interval, rollup_every):
    if (type(pid) is not int or not 0 < pid < 2**31 or type(ticks) is not int
            or not 0 < ticks < 2**64 or type(interval) is not int or interval < 5
            or not isinstance(build_id, str) or not pico_boot.BUILD_ID.fullmatch(build_id)
            or type(rollup_every) is not int or (rollup_every and rollup_every < 30)):
        raise ValueError("Invalid game identity or sampling interval")
    probe = -(-rollup_every // interval) if rollup_every else 0
    game = shlex.join(("run-as", pico_boot.APP, "sh", "-c", GAME_READ, "game", str(pid), str(ticks),
                       pico_boot.MARKER, build_id))
    rollup = shlex.join(("run-as", pico_boot.APP, "sh", "-c", ROLLUP_READ, "game", str(pid), str(ticks)))
    return r"""
set -eu
uptime() { awk 'NR==1 {print $1; exit}' /proc/uptime; }
sampling_failed() {
    if test "$1" -eq 3; then
        printf 'end game-exited\n'
        exit 0
    fi
    exit "$1"
}
index=0
pagesize=$(getconf PAGE_SIZE 2>/dev/null) || pagesize=-
case "$pagesize" in ''|*[!0-9]*) pagesize=- ;; esac
printf 'page-size %s\n' "$pagesize"
while :; do
    before=$(uptime)
    game=$(__GAME__ 2>/dev/null) || sampling_failed "$?"
    available=$(awk '$1=="MemAvailable:"{print $2; exit}' /proc/meminfo 2>/dev/null) || available=-
    vm=$(awk '$1=="pswpin"{i=$2} $1=="pswpout"{o=$2}
        END {print (i==""?"-":i), (o==""?"-":o)}' /proc/vmstat 2>/dev/null) || vm='- -'
    psi=$(awk '{for (i=2;i<=NF;i++) if ($i ~ /^total=[0-9]+$/) {
        sub(/^total=/,"",$i); v[$1]=$i
    }} END {print ("some" in v?v["some"]:"-"), ("full" in v?v["full"]:"-")}' \
        /proc/pressure/memory 2>/dev/null) || psi='- -'
    after=$(uptime)
    printf 'sample %s %s %s %s %s %s\n' "$before" "$after" "$game" "${available:--}" "$vm" "$psi"
    if test __PROBE__ -gt 0 && test "$index" -eq 0; then
        before=$(uptime)
        rollup=$(__ROLLUP__ 2>/dev/null) || sampling_failed "$?"
        after=$(uptime)
        printf 'rollup %s %s %s\n' "$before" "$after" "$rollup"
    fi
    index=$((index+1))
    if test "$index" -ge __PROBE__; then index=0; fi
    sleep __INTERVAL__
done
""".replace("__GAME__", game).replace("__ROLLUP__", rollup).replace(
        "__PROBE__", str(probe)
    ).replace("__INTERVAL__", str(interval))


def parse_sample(line):
    kind, before, after, *values = line.split()
    if kind not in ("sample", "rollup"):
        raise ValueError("Unexpected memory observation kind")
    fields = FIELDS if kind == "sample" else ("pss_kib", "swap_pss_kib")
    if len(values) != len(fields) or not all(re.fullmatch(r"[0-9]+\.[0-9]{2}", s) for s in (before, after)):
        raise ValueError("Malformed memory observation")
    first = window_pressure.seconds_ns(before)
    last = window_pressure.seconds_ns(after) + pico_boot.UPTIME_STEP_NS - 1
    if first > last:
        raise ValueError("Reversed observation clock")
    counters = {name: window_pressure.value({name: value}, name) for name, value in zip(fields, values)}
    return {"kind": kind, "first_ns": first, "last_ns": last, **counters}


def collect(process, out, earliest_ns):
    samples = 0
    ended = False
    page_size = None
    started = False
    previous = earliest_ns
    try:
        for line in process.stdout:
            if ended:
                raise ValueError("Observation received after game exit")
            if line.startswith("page-size "):
                fields = line.split()
                if started or len(fields) != 2:
                    raise ValueError("Malformed or repeated device page-size observation")
                page_size = window_pressure.value({"page_size_bytes": fields[1]}, "page_size_bytes")
                if page_size is not None and (not 4096 <= page_size <= 65536 or page_size & (page_size-1)):
                    raise ValueError("Device page size is outside the supported byte range")
                started = True
                continue
            if line.rstrip("\n") == "end game-exited":
                ended = True
                continue
            sample = parse_sample(line)
            if sample["first_ns"] < previous:
                raise ValueError("Memory stream clock regressed")
            previous = sample["first_ns"]
            sample["page_size_bytes"] = page_size
            out.write(json.dumps(sample) + "\n")
            samples += sample["kind"] == "sample"
            started = True
        if process.wait() != 0 or not ended:
            print("Memory observation stream disconnected or stopped unexpectedly. Saved rows were kept.", file=sys.stderr)
            return 1
    except KeyboardInterrupt:
        if samples:
            return 0
    if not samples:
        print("Memory observation stream ended before its first verified sample.", file=sys.stderr)
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--serial", default=os.environ.get("ANDROID_SERIAL"))
    parser.add_argument("--interval", type=int, default=5)
    parser.add_argument("--rollup-every", type=int, default=0, help="optional sparse rollup, at least 30s")
    args = parser.parse_args()
    if not args.serial or not args.output.resolve().is_relative_to(LOCAL_BUILD):
        parser.error("Select a device and a new output inside the local build directory")
    os.umask(0o077)
    try:
        record = boot_compare.load_json(args.boot)
        run = boot_stages.read_run(record, boot_compare.PICO)
        command = stream_command(record["pid"], record["start_ticks"], record["build_id"],
                                 args.interval, args.rollup_every)
        with args.output.open("x", encoding="ascii", buffering=1) as out:
            identity = {key: record[key] for key in ("pid", "start_ticks", "build_id", "clock")}
            out.write(json.dumps({"version": 1, **identity}) + "\n")
            with subprocess.Popen(["adb", "-s", args.serial, "shell", "-T", command],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as process:
                try:
                    return collect(process, out, run.process_created.earliest_ns)
                finally:
                    if process.poll() is None:
                        process.terminate()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        parser.error("Could not verify or save the process memory observations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
