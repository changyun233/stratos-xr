#!/usr/bin/env python3
"""Count page-fault deltas by role in two read-only snapshots of this game."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shlex
import subprocess

if __package__:
    from . import boot_compare, boot_stages, pico_boot, window_pressure
    from .boot_memory_watch import LOCAL_BUILD, run_key
else:
    import boot_compare
    import boot_stages
    import pico_boot
    import window_pressure
    from boot_memory_watch import LOCAL_BUILD, run_key

ROLES = {"main", "worker", "long_worker", "render", "wine_threadpool", "other"}
FAULTS = ("minor", "major")
# A single awk reads both process boundaries and all task stat files in a
# snapshot. The wire data includes ephemeral numeric identities for matching.
# Neither task names nor task identities are saved to disk or stdout.
DEVICE_AWK = r"""
function stat(path, default_role,    line,fields,prefix,n,rest,name,tid,role,result) {
    result=(getline line < path)
    close(path)
    if (result != 1) return 0
    prefix=line
    sub(/ .*/, "", prefix)
    if (prefix !~ /^[0-9]+$/) return 0
    tid=prefix
    rest=line
    sub(/^.*\) /,"",rest)
    if (rest==line) return 0
    n=split(rest,fields," ")
    if (n < 20 || fields[1] ~ /^[ZXx]$/ || fields[8] !~ /^[0-9]+$/ ||
        fields[10] !~ /^[0-9]+$/ || fields[20] !~ /^[0-9]+$/) return 0
    if (default_role!="T") {
        if (tid!=target || fields[20]!=ticks) return 0
        print default_role,fields[8],fields[10]
        return 1
    }
    name=substr(line,length(prefix)+3,length(line)-length(rest)-length(prefix)-4)
    if (tid==target) role="main"
    else if (name ~ /^ACE: WorkerThr/) role="worker"
    else if (name ~ /^ACE: LongWorke/) role="long_worker"
    else if (name ~ /^ACE: Render/) role="render"
    else if (name=="wine_threadpool") role="wine_threadpool"
    else role="other"
    print "T",tid,fields[20],role,fields[8],fields[10]
    return 1
}
BEGIN {
    if (!stat("/proc/" target "/stat","P0")) exit 3
    missed=0
    for (i=1;i<ARGC;i++)
        if (!stat(ARGV[i],"T")) missed++
    print "U",missed
    if (!stat("/proc/" target "/stat","P1")) exit 3
    exit
}
"""
SNAPSHOT = r"""
test -f "$3" && test ! -L "$3" || exit 4
test "$(awk '$1=="2537590" {print $2; exit}' "$3")" = "$4" || exit 4
awk -v target="$1" -v ticks="$2" __AWK__ "/proc/$1/task/"*/stat
""".replace("__AWK__", shlex.quote(DEVICE_AWK))


def device_command(record, seconds):
    pid, ticks, build = boot_stages.identity(record)
    if not isinstance(build,str) or not pico_boot.BUILD_ID.fullmatch(build) or not 2 <= seconds <= 10:
        raise ValueError("Provide a normal game boot record and a 2–10 second interval")
    app = shlex.join(("run-as",pico_boot.APP,"sh","-c",SNAPSHOT,"game",str(pid),str(ticks),
                      pico_boot.MARKER,build))
    return r"""
set -eu
snap() {
    before=$(awk 'NR==1{print $1;exit}' /proc/uptime)
    printf 'B %s\n' "$before"
    __APP__
    after=$(awk 'NR==1{print $1;exit}' /proc/uptime)
    printf 'E %s\n' "$after"
}
snap
sleep __SECONDS__
snap
""".replace("__APP__",app).replace("__SECONDS__",str(seconds))


def uint(raw):
    value = window_pressure.value({"value":raw},"value")
    if value is None:
        raise ValueError("Missing fault snapshot counter")
    return value


def read_snapshots(text):
    snapshots = []
    sample = None
    for line in text.splitlines():
        label,*fields = line.split()
        if label == "B" and len(fields)==1 and sample is None:
            sample = {"first_ns":window_pressure.seconds_ns(fields[0]), "tasks":{}}
        elif sample is None:
            raise ValueError("Fault observation outside a snapshot")
        elif label in ("P0","P1","U") and label not in sample and len(fields)==(1 if label=="U" else 2):
            sample[label] = list(map(uint, fields))
        elif label == "T" and len(fields)==5:
            tid,ticks,role,a,b = fields
            ident = uint(tid)
            if not ident or ident in sample["tasks"] or role not in ROLES:
                raise ValueError("Ambiguous task in fault snapshot")
            sample["tasks"][ident] = (uint(ticks),role,uint(a),uint(b))
        elif label=="E" and len(fields)==1 and {"P0","P1","U"} <= set(sample):
            sample["last_ns"] = window_pressure.seconds_ns(fields[0])+pico_boot.UPTIME_STEP_NS-1
            if sample["last_ns"]<sample["first_ns"] or not sample["tasks"]:
                raise ValueError("Empty or reversed fault snapshot")
            snapshots.append(sample)
            sample = None
        else:
            raise ValueError("Malformed fault snapshot")
    if sample is not None or len(snapshots)!=2 or snapshots[0]["last_ns"]>=snapshots[1]["first_ns"]:
        raise ValueError("Expected two ordered, complete fault snapshots")
    return snapshots


def aggregate(before, after, main_pid):
    tasks_before,tasks_after = before["tasks"],after["tasks"]
    if any(tasks.get(main_pid, (0, None))[1] != "main" for tasks in (tasks_before,tasks_after)):
        raise ValueError("Verified snapshots did not both include the main thread")
    stable = {}
    unmatched = Counter()
    roles = {role:Counter() for role in sorted(ROLES)}
    for tid,(ticks,role,minor,major) in tasks_before.items():
        value = tasks_after.get(tid)
        if value is None:
            unmatched["vanished"] += 1
        elif value[:2]!=(ticks,role):
            unmatched["identity_or_role_changed"] += 1
        elif value[2]<minor or value[3]<major:
            raise ValueError("Task fault counters regressed")
        else:
            stable[tid] = role
            roles[role].update({"tasks":1,"minor":value[2]-minor,"major":value[3]-major})
    unmatched["new"] = len(tasks_after.keys()-tasks_before.keys())
    unmatched["unreadable_before"], = before["U"]
    unmatched["unreadable_after"], = after["U"]
    if main_pid not in stable:
        raise ValueError("Main task identity changed")
    process, residual = {},{}
    for i,fault in enumerate(FAULTS):
        observations = [before["P0"][i],before["P1"][i],after["P0"][i],after["P1"][i]]
        if observations!=sorted(observations):
            raise ValueError("Process fault totals regressed")
        low,high = observations[2]-observations[1],observations[3]-observations[0]
        observed = sum(role[fault] for role in roles.values())
        if observed>high:
            raise ValueError("Matched task deltas exceed process fault bounds")
        process[fault] = [low,high]
        residual[fault] = [max(0,low-observed),high-observed]
    return {"snapshot_elapsed_ns":[s["last_ns"]-s["first_ns"] for s in (before,after)],
            "elapsed_ns":[after["first_ns"]-before["last_ns"],after["last_ns"]-before["first_ns"]],
            "role_deltas":{name:dict(data) for name,data in roles.items() if data},
            "unmatched":dict(unmatched),"process_fault_bounds":process,"unassigned_fault_bounds":residual}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--seconds",type=int,default=5)
    parser.add_argument("--serial",default=os.environ.get("ANDROID_SERIAL"))
    args = parser.parse_args()
    if not args.serial or not args.output.resolve().is_relative_to(LOCAL_BUILD):
        parser.error("Select a device and a new output under local build")
    os.umask(0o077)
    try:
        record = boot_compare.load_json(args.boot)
        run = boot_stages.read_run(record,boot_compare.PICO)
        command = device_command(record,args.seconds)
        with args.output.open("x",encoding="ascii") as out:
            result = subprocess.run(["adb","-s",args.serial,"shell","-T",command],
                                    capture_output=True,text=True,timeout=25,check=True)
            first,last = read_snapshots(result.stdout)
            if first["first_ns"] < run.process_created.earliest_ns:
                raise ValueError("Snapshot preceded verified game lifetime")
            data = aggregate(first,last,record["pid"])
            data["run_key"] = run_key(record)
            data["sample_boottime_ns"] = [
                [snapshot["first_ns"],snapshot["last_ns"]] for snapshot in (first,last)
            ]
            data["age_s"] = [(first["first_ns"]-run.process_created.latest_ns)/1e9,
                             (last["last_ns"]-run.process_created.earliest_ns)/1e9]
            json.dump(data,out,indent=2)
            out.write("\n")
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):
        parser.error("Two safe game task-stat snapshots were not available")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
