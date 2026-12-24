#!/usr/bin/env python3
"""Read only sanitized 4K frame-report increments from an already audited log."""

import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess

if __package__:
    from . import boot_compare, boot_stages, pico_boot, window_codec_evidence, window_pressure
    from .boot_memory_watch import LOCAL_BUILD, run_key
else:
    import boot_compare
    import boot_stages
    import pico_boot
    import window_codec_evidence
    import window_pressure
    from boot_memory_watch import LOCAL_BUILD, run_key

# The object name is transient inside awk. The output contains time and totals
# only. Retain one pending line so a partial trailing append can be excluded.
FRAME_AWK = r"""
function consume(line,    fields,n,i,frames,total,clock,clock_parts,clock_part,stamp,object) {
    n=split(line,fields,/[[:space:]]+/)
    if (n<9 || fields[2]!=pid || line !~ /gststratos[.]c:[0-9]+:publish:<[A-Za-z0-9_-]+> hardware-output /) return
    if (line !~ /hardware-output component=c2[.]qti[.]avc[.]decoder size=3840x2160 format=NV12 /) return
    if (fields[1] !~ /^[0-9]+:[0-5][0-9]:[0-5][0-9][.][0-9]+$/) { invalid++; return }
    split(fields[1],clock_parts,":")
    split(clock_parts[3],clock_part,".")
    if (length(clock_part[2])>9) { invalid++; return }
    clock=(clock_parts[1]*3600+clock_parts[2]*60+clock_part[1])*1000000000
    stamp=clock + (clock_part[2]*10^(9-length(clock_part[2])))
    match(line, /:publish:<[A-Za-z0-9_-]+>/)
    object=substr(line,RSTART+10,RLENGTH-11)
    for (i=1;i<=n;i++) {
        if (fields[i] ~ /^frames=[0-9]+$/) frames=substr(fields[i],8)+0
        if (fields[i] ~ /^total=[0-9]+$/) total=substr(fields[i],7)+0
    }
    if (!frames || !total || frames>total || (accepted && stamp<last)) { invalid++; return }
    if (object in seen) {
        if (total<seen[object] || total==frames) restarts++
        else if (total-seen[object]!=frames) discontinuities++
    } else instances++
    seen[object]=total
    if (!accepted) first=stamp
    last=stamp
    accepted++
    output+=frames
}
NR==1 && skip { next }
{
    if (pending) consume(previous)
    previous=$0
    pending=1
}
END {
    if (pending && terminated) consume(previous)
    printf "%.0f %.0f %.0f %.0f %.0f %.0f %.0f %.0f\n",
        accepted,output,instances,restarts,discontinuities,invalid,first,last
}
"""

CHECK_LOG = r"""
ticks() { sed 's/^.*) //' "/proc/$1/stat" | awk '$1 !~ /^[ZXx]$/ && $20 ~ /^[0-9]+$/ { print $20; exit }'; }
test "$(ticks "$1")" = "$2" || exit 3
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4 || exit 3
test -f files/imagefs/home/xuser-4/.stratos-ui-test || exit 3
file="files/imagefs/home/xuser-4/$3/video-$1.log"
test -f "$file" && test ! -L "$file" || exit 3
exec 3< "$file"
log="/proc/$$/fd/3"
check_log() {
    test "$(stat -Lc '%d:%i' "$log")" = "$1" &&
    test "$(stat -c '%d:%i' "$file")" = "$1" &&
    test "$(head -c 128 "$log" | sha256sum | cut -d ' ' -f1)" = "$2"
}
check_log "$4" "$5" || exit 3
size=$(stat -Lc '%s' "$log")
test "$size" -ge "$6" || exit 3
tail_digest() {
    tail -c "+$(($1-127))" "$log" | head -c 128 | sha256sum | cut -d ' ' -f1
}
"""

START = CHECK_LOG + r"""
anchor=$(tail_digest "$size")
test "$(ticks "$1")" = "$2" || exit 3
printf '%s %s\n' "$size" "$anchor"
"""

END = CHECK_LOG + r"""
offset=$7
length=$((size-offset))
test "$length" -gt 0 && test "$length" -le 1048576 || exit 3
test "$(tail_digest "$offset")" = "$8" || exit 3
newline() {
    test "$(dd if="$log" bs=1 skip="$1" count=1 2>/dev/null | wc -l)" -eq 1
}
skip=1
terminated=0
if newline "$((offset-1))"; then skip=0; fi
if newline "$((size-1))"; then terminated=1; fi
result=$(tail -c "+$((offset+1))" "$log" | head -c "$length" |
    awk -v pid="$1" -v skip="$skip" -v terminated="$terminated" __FRAME_AWK__) || exit 3
check_log "$4" "$5" || exit 3
test "$(stat -Lc '%s' "$log")" -ge "$size" || exit 3
test "$(tail_digest "$offset")" = "$8" || exit 3
test "$(ticks "$1")" = "$2" || exit 3
printf '%s\n' "$result"
""".replace("__FRAME_AWK__", shlex.quote(FRAME_AWK))


def device_command(record, audit, seconds):
    pid, ticks, _ = boot_stages.identity(record)
    if (not 30<=seconds<=60 or window_codec_evidence._snapshot_issues(audit,"baseline")
            or audit["pid"]!=pid or audit["start_ticks"]!=ticks or not audit.get("gpu_color_sha256")):
        raise ValueError("Require a same-run audited hardware-video snapshot and 30–60 seconds")
    base = ("run-as",pico_boot.APP,"sh","-c")
    args = ("video",str(pid),str(ticks),audit["profile"],audit["log_identity"],
            audit["log_head_sha256"],str(audit["log_size"]))
    start = shlex.join((*base,START,*args))
    end = shlex.join((*base,END,*args))
    return r"""
set -eu
uptime() { awk 'NR==1{print $1;exit}' /proc/uptime; }
before=$(uptime)
checkpoint=$(__START__) || exit 21
set -- $checkpoint
test "$#" -eq 2 || exit 3
after=$(uptime)
printf 'B %s %s\n' "$before" "$after"
sleep __SECONDS__
before=$(uptime)
summary=$(__END__ "$1" "$2") || exit 22
after=$(uptime)
printf 'E %s %s %s\n' "$before" "$after" "$summary"
""".replace("__START__",start).replace("__END__",end).replace("__SECONDS__",str(seconds))


class VideoReportError(ValueError):
    """A report-validation error with an explicitly sanitized message."""


def parse_observation(text, created):
    lines = text.splitlines()
    if len(lines)!=2:
        raise VideoReportError("Expected two sanitized video endpoints")
    a,b = (line.split() for line in lines)
    if len(a)!=3 or len(b)!=11 or a[0]!="B" or b[0]!="E":
        raise VideoReportError("Malformed video endpoints")
    first,last,low,high = (
        window_pressure.seconds_ns(value) for value in (*a[1:],*b[1:3])
    )
    last += pico_boot.UPTIME_STEP_NS-1
    high += pico_boot.UPTIME_STEP_NS-1
    if not created.latest_ns<=first<=last<low<=high:
        raise VideoReportError("Video endpoint clocks did not bracket the verified game")
    integers = [window_pressure.value({"value":word},"value") for word in b[3:]]
    if None in integers:
        raise VideoReportError("Missing video count")
    rows,frames,instances,restarts,discontinuities,invalid,log_first,log_last = integers
    if not rows and not invalid:
        raise VideoReportError("No matching 4K hardware reports in this interval")
    if invalid or discontinuities:
        raise VideoReportError(f"4K hardware report verification failed ({invalid} invalid, {discontinuities} discontinuous)")
    if not instances or instances>rows or frames<rows or restarts>rows-instances or log_last<log_first:
        raise VideoReportError("No continuous valid 4K hardware frame reports")
    return {"start_boottime_ns":[first,last],"end_boottime_ns":[low,high],
            "age_seconds":[(first-created.latest_ns)/1e9,(high-created.earliest_ns)/1e9],
            "elapsed_ns":[low-last,high-first],"reported_frames":frames,"reports":rows,
            "observed_instances":instances,"observed_restarts":restarts,
            "relative_log_ns":[log_first,log_last],"log_report_span_ns":log_last-log_first}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot",type=Path)
    parser.add_argument("audited_video",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--seconds",type=int,default=30)
    parser.add_argument("--serial",default=os.environ.get("ANDROID_SERIAL"))
    args = parser.parse_args()
    if not args.serial or not args.output.resolve().is_relative_to(LOCAL_BUILD):
        parser.error("Select a device and a new output inside local build")
    os.umask(0o077)
    try:
        record = boot_compare.load_json(args.boot)
        boot = boot_stages.read_run(record,boot_compare.PICO)
        if boot.process_created is None:
            raise ValueError("Game creation was not verified")
        audit = boot_compare.load_json(args.audited_video)
        command = device_command(record,audit,args.seconds)
        with args.output.open("x",encoding="ascii") as out:
            result = subprocess.run(["adb","-s",args.serial,"shell","-T",command],
                                    capture_output=True,text=True,timeout=args.seconds+15,check=True)
            report = parse_observation(result.stdout,boot.process_created)
            report["run_key"] = run_key(record)
            json.dump(report,out,indent=2)
            out.write("\n")
    except subprocess.CalledProcessError as exc:
        parser.error({21: "Hardware video start identity or log anchor check failed",
                      22: "Hardware video end identity, append length, or log anchor check failed"}
                     .get(exc.returncode, "Video observation transport failed"))
    except VideoReportError as exc:
        parser.error(str(exc))
    except (ValueError,KeyError,OSError,subprocess.SubprocessError):
        parser.error("No valid interval from the already verified hardware frame log")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
