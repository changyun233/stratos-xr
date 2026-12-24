#!/usr/bin/env python3
"""Capture two independent Android PMU sample streams for one verified game run."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

if __package__:
    from . import boot_compare, pico_boot, fex_profile_device
else:
    import boot_compare
    import pico_boot
    import fex_profile_device


LOCAL_BUILD = Path(__file__).resolve().parents[1] / "build"
PUBLIC_COMPONENTS = {
    "external_pico_system": ("com.picoxr.systemui", "com.picoxr.launcher"),
    "external_winlator_host": ("com.winlator.cmod", "com.winlator.cmod:vr_process",
                               "com.winlator.cmod:restore_process"),
    "external_wine_other": ("services.exe", "winedevice.exe", "rpcss.exe", "plugplay.exe"),
    "external_media_compositor": ("surfaceflinger", "media.codec", "media.swcodec", "media.extractor",
                                  "mediaserver", "audioserver", "cameraserver"),
    "external_other_known": ("system_server", "init", "zygote", "zygote64", "servicemanager", "hwservicemanager"),
}
COMPONENTS_BY_NAME = {name: role for role, names in PUBLIC_COMPONENTS.items() for name in names}


def component_snapshot(adb):
    """Return selected public names and numeric identity inside the host process."""
    names = shlex.join(COMPONENTS_BY_NAME)
    raw_command = r"""
start_ticks() {
    sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null |
        awk '$1 !~ /^[ZXx]$/ && $20 ~ /^[0-9]+$/ { print $20; exit }'
}
for name in __NAMES__; do
    set -- $(pidof "$name" 2>/dev/null)
    test "$#" -eq 1 || continue
    case "$1" in ''|*[!0-9]*) continue ;; esac
    pid=$1
    ticks=$(start_ticks "$pid")
    test -n "$ticks" || continue
    test "$(pidof "$name" 2>/dev/null)" = "$pid" || continue
    test "$(start_ticks "$pid")" = "$ticks" || continue
    printf '%s %s %s\n' "$name" "$pid" "$ticks"
done
""".replace("__NAMES__", names)
    try:
        raw = pico_boot.shell(adb, raw_command)
        snapshot = {}
        for line in raw.decode("ascii").splitlines():
            name, pid, ticks = line.split()
            if (name not in COMPONENTS_BY_NAME or name in snapshot or not pid.isdecimal()
                    or not ticks.isdecimal() or not 0 < int(pid) < 2**31 or not 0 <= int(ticks) < 2**64):
                return {}
            snapshot[name] = (int(pid), int(ticks))
        return snapshot
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def stable_component_roles(before, after, game_pid):
    before_counts = Counter(pid for pid, ticks in before.values())
    after_counts = Counter(pid for pid, ticks in after.values())
    return sorted([
        {"pid": pid, "role": COMPONENTS_BY_NAME[name]}
        for name, (pid, ticks) in before.items()
        if (pid != game_pid and after.get(name) == (pid, ticks)
            and before_counts[pid] == after_counts[pid] == 1)
    ], key=lambda row: row["pid"])


def config(pid, sched, memory=False, *, misses=False):
    if type(pid) is not int or not 0 < pid < 2**31:
        raise ValueError("Invalid target PID")
    if memory and not sched:
        raise ValueError("--memory requires --sched")
    text = "duration_ms: 5000\nbuffers { size_kb: 2048 fill_policy: DISCARD }\n"
    # Independent leaders work on PICO where follower events produced an empty trace.
    events = ("HW_CACHE_MISSES", "HW_BRANCH_MISSES") if misses else ("HW_CPU_CYCLES", "HW_INSTRUCTIONS")
    for counter in events:
        text += f"""data_sources {{ config {{
  name: "linux.perf"
  target_buffer: 0
  perf_event_config {{
    timebase {{ frequency: 47 counter: {counter} }}
    callstack_sampling {{ scope {{ target_pid: {pid} }} }}
  }}
}} }}
"""
    if sched:
        text += """buffers { size_kb: 8192 fill_policy: RING_BUFFER }
data_sources { config {
  name: "linux.ftrace"
  target_buffer: 1
  ftrace_config {
    ftrace_events: "sched/sched_switch"
    ftrace_events: "sched/sched_waking"
    ftrace_events: "power/cpu_frequency"
"""
        if memory:
            text += """    ftrace_events: "vmscan/mm_vmscan_direct_reclaim_begin"
    ftrace_events: "vmscan/mm_vmscan_direct_reclaim_end"
"""
        text += """    compact_sched { enabled: true }
  }
} }
"""
    if memory:
        # Keep system-wide counters out of the PMU buffer.
        text += """data_sources { config {
  name: "linux.sys_stats"
  target_buffer: 1
  sys_stats_config {
    psi_period_ms: 250
    cpufreq_period_ms: 250
  }
} }
"""
    return text


def verify(adb, run):
    identity = pico_boot.read_identity(adb, run["pid"])
    status = pico_boot.observe(identity, pico_boot.read_clock(adb))
    expected = pico_boot.boot_record(status, run["cache_state"])
    for key in ("pid", "start_ticks", "build_id", "clock", "process_created"):
        if run.get(key) != expected[key]:
            raise ValueError(f"Game run changed or boot record mismatch ({key})")
    if pico_boot.shell(adb, "getprop security.perf_harden").strip() != b"1":
        raise ValueError("Expected original PICO profiling policy")
    return status["observed"]


def record(adb, run, output, sched, memory=False, jit_wine_pid=None, jit_mode="oryon-jit", misses=False,
           component_roles=False):
    boot_compare.read_run(run, boot_compare.PICO)
    if type(run.get("start_ticks")) is not int or output.suffix != ".pftrace":
        raise ValueError("Provide a complete process identity and new .pftrace output")
    if component_roles and (not sched or not output.resolve().is_relative_to(LOCAL_BUILD)):
        raise ValueError("--component-roles requires --sched and a trace output inside the local build directory")
    pbtxt = config(run.get("pid"), sched, memory, misses=misses)
    if any(output.with_suffix(ext).exists() for ext in (".pbtxt", ".pftrace", ".capture.json")):
        raise FileExistsError("Choose a fresh trace name")
    if jit_wine_pid is not None:
        if jit_mode not in ("oryon-jit", "oryon-ir"):
            raise ValueError("Expected a JIT diagnostic mode")
        if not sched or type(jit_wine_pid) is not int or not 0 < jit_wine_pid < 2**32:
            raise ValueError("JIT attribution needs --sched and a valid Wine PID")
        pre, post = (output.with_name(output.stem + suffix) for suffix in ("-pre.bin", "-post.bin"))
        if any(f.exists() or f.is_symlink() for f in (post, post.with_suffix(".json"))):
            raise FileExistsError("Choose a fresh JIT capture name")
        fex_profile_device.capture(adb, run, jit_wine_pid, pre, jit_mode)
    components_before = component_snapshot(adb) if component_roles else {}
    before = verify(adb, run)
    with output.with_suffix(".pbtxt").open("x") as f:
        f.write(pbtxt)
    proc = subprocess.run(adb + ["shell", "-T", "perfetto --txt -c - -o -"],
                          input=pbtxt.encode(), capture_output=True, timeout=25, check=True)
    after = verify(adb, run)
    components_after = component_snapshot(adb) if component_roles else {}
    if after["earliest_ns"] <= before["latest_ns"] or len(proc.stdout) < 4096:
        raise ValueError("No substantial Perfetto output or inconsistent device clock")
    with output.open("xb") as f:
        f.write(proc.stdout)
    meta = {key: run[key] for key in ("pid", "start_ticks", "build_id", "clock")}
    meta.update(before=before, after=after, bytes=len(proc.stdout), sched=sched)
    if misses:
        meta["misses"] = True
    if memory:
        meta["memory"] = True
    if component_roles:
        meta["public_component_roles"] = {
            "version": 1,
            "trace_sha256": hashlib.sha256(proc.stdout).hexdigest(),
            "roles": stable_component_roles(components_before, components_after, run["pid"]),
        }
    with output.with_suffix(".capture.json").open("x") as f:
        json.dump(meta, f, indent=2)
        f.write("\n")
    if jit_wine_pid is not None:
        fex_profile_device.capture(adb, run, jit_wine_pid, post, jit_mode)
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--serial", default=os.environ.get("ANDROID_SERIAL"))
    parser.add_argument("--misses", action="store_true",
                        help="Sample cache and branch misses instead of cycles and instructions")
    parser.add_argument("--sched", action="store_true", help="include device scheduling in a separate buffer")
    parser.add_argument("--component-roles", action="store_true",
                        help="match approved public processes across a sched window inside local build")
    parser.add_argument("--memory", action="store_true",
                        help="include system PSI, per-CPU frequency polls and direct reclaim events (requires --sched)")
    parser.add_argument("--jit-wine-pid", type=int, help="Bracket trace with diagnostic snapshots using the Wine game PID")
    parser.add_argument("--jit-mode", choices=("oryon-jit", "oryon-ir"), default="oryon-jit")
    args = parser.parse_args()
    if args.jit_mode == "oryon-ir" and not args.jit_wine_pid:
        parser.error("oryon-ir requires --jit-wine-pid")
    if args.memory and not args.sched:
        parser.error("--memory requires --sched")
    if args.component_roles and not args.sched:
        parser.error("--component-roles requires --sched")
    if not args.serial:
        parser.error("Select a device using ANDROID_SERIAL or --serial")
    os.umask(0o077)
    try:
        meta = record(["adb", "-s", args.serial], boot_compare.load_json(args.boot), args.output,
                      args.sched, memory=args.memory, jit_wine_pid=args.jit_wine_pid, jit_mode=args.jit_mode,
                      misses=args.misses, component_roles=args.component_roles)
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"boot profile: {exc}")
    print(json.dumps({key: value for key, value in meta.items() if key != "public_component_roles"}))
    print("Captured. Verify per-event coverage before using the trace.", file=sys.stderr)


if __name__ == "__main__":
    main()
