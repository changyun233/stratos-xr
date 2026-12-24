#!/usr/bin/env python3
"""Mark a stable in-game scene and collect a forward-only 120 s Present window."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

if __package__:
    from . import window_fps as fps
    from .window_1080 import CFG, profile
    from .window_fex import BASE, ROOT, sha
    from .window_pages import APP, CHECK
    from .window_codec_evidence import collect_codec_evidence, compare_codec_evidence
else:
    import window_fps as fps
    from window_1080 import CFG, profile
    from window_fex import BASE, ROOT, sha
    from window_pages import APP, CHECK
    from window_codec_evidence import collect_codec_evidence, compare_codec_evidence


TRACE_NAME = re.compile(r"window-present-\d+-\d+-\d+\.csv")


def device(command):
    return subprocess.check_output(["adb", "shell", "-T", shlex.join(
        ["run-as", APP, "sh", "-ec", CHECK + command])], timeout=20)


def config_digest():
    raw = device(f'cat "{CFG}"')
    if profile(raw) != raw:
        raise ValueError("Native-resolution profile changed")
    # Do not export the full configuration or any user directory names.
    graphics = raw.split(b"{Graphics\n" if b"{Graphics\n" in raw else b"{Graphics\r\n")
    if len(graphics) != 2 or b"{GraphicsVR" not in graphics[1]:
        raise ValueError("Missing desktop graphics options")
    return sha(graphics[1].split(b"{GraphicsVR", 1)[0])


def stream_guard(pid, name, token=None):
    if not TRACE_NAME.fullmatch(name) or not isinstance(pid, int) or pid < 1:
        raise ValueError("Expected the current game PID and a Present CSV basename")
    if token is not None and not re.fullmatch(r"[0-9]+:[0-9]+:[0-9]+", token):
        raise ValueError("Invalid process or file identifier")
    return f"""
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test "$(cat /proc/{pid}/cpuset)" = /top-app
ps -A -o PID,NAME | awk '$1 == {pid} && /MSFS2024.*FlightSimulator2024[.]exe$/ {{ok=1}} END {{exit !ok}}'
cd {BASE}
test ! -L {name} && test -s {name} || exit 1
exec 3< {name}
ticks=$(sed 's/^.*) //' /proc/{pid}/stat | awk '{{print $20}}')
identity="$ticks:$(stat -Lc '%d:%i' /proc/$$/fd/3)"
""" + (f'test "$identity" = "{token}"\n' if token is not None else "")


def identify(pid, name):
    token = device(stream_guard(pid, name) + 'echo "$identity"').decode().strip()
    # Android and Wine number the same process differently. Match the live
    # foreground AceApp PID, not the most recent CSV in the directory.
    probe = subprocess.check_output([ROOT / "scripts/live-probe.sh", "window"], timeout=30)
    wine_pid = name.split("-")[2]
    if (not re.search(rb"^gamePid=" + wine_pid.encode() + rb" visible=\d+ dialogs=0", probe, re.M)
            or b"messagePump=responded" not in probe
            or b"class=AceApp size=1920x1080 enabled=1 foreground=1" not in probe):
        raise ValueError("Expected the live foreground 1080p MSFS swap chain")
    return token


def read_point(pid, name, token):
    return parse_point(device(stream_guard(pid, name, token) + "tail -n 1 <&3"))


def export_trace(pid, name, token):
    return device(stream_guard(pid, name, token) + "cat <&3")


def parse_point(line):
    fields = line.decode("ascii").strip().split(",")
    if len(fields) != 6 or fields[2:] != ["1920", "1080", "1920", "1080"]:
        raise ValueError("No full native 1080p Present in this sample")
    return fps.parse_uint(fields[1], "timestamp_ns")


def send_keep_alive_jitter(dx):
    """Send a harmless 1px relative WM_MOUSEMOVE jitter to reset MSFS 2024's 60s AFK cap."""
    step = 1 if dx >= 0 else -1
    subprocess.run([ROOT / "scripts/live-probe.sh", "mousemove-rel", str(step), "0"],
                   timeout=15, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def capture(pid, name, scene, *, conversion_trace=False, conversion_meta=False, gpu_color=False,
            keep_alive_sec=None, keep_alive_fn=None):
    if keep_alive_sec is not None and (type(keep_alive_sec) is not int or not 10 <= keep_alive_sec <= 55):
        raise ValueError("keep_alive_sec must be an integer between 10 and 55 seconds")
    # Select the scene before starting. Never infer the start from a good frame rate.
    graphics = config_digest()
    token = identify(pid, name)
    if __package__:
        from .window_hwvideo import color_filter, hardware_plugin
    else:
        from window_hwvideo import color_filter, hardware_plugin
    plugin_sha = None
    if conversion_trace or conversion_meta:
        plugin_sha = sha(hardware_plugin(conversion_trace, conversion_meta=conversion_meta))
    color = {"expected_color_sha256": sha(color_filter())} if gpu_color else {}
    before = collect_codec_evidence(pid, device, expected_plugin_sha256=plugin_sha, **color)
    if not before["verified"]:
        raise ValueError("No verified hardware video output: " + ", ".join(before["acceptance_issues"]))
    if str(before["start_ticks"]) != token.split(":")[0]:
        raise ValueError("Hardware evidence belongs to another process")
    first = read_point(pid, name, token)
    time.sleep(2)
    cursor = read_point(pid, name, token)
    if cursor <= first:
        raise ValueError("Selected Present stream is not live")
    start = cursor + 4 * fps.NANOSECONDS
    end = start + fps.MIN_DURATION_NS
    folder = ROOT / "build" / "benchmarks" / f"{scene}-{start}"
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    print(f"{scene} {start}..{end} ns in {folder}", flush=True)
    deadline = time.monotonic() + 240
    last_keep_alive = time.monotonic()
    keep_alive_count = 0
    jitter_fn = keep_alive_fn if keep_alive_fn is not None else send_keep_alive_jitter
    while cursor < end:
        left = deadline - time.monotonic()
        if left <= 0:
            raise ValueError("Present stream did not cover the scene")
        if keep_alive_sec is not None and (time.monotonic() - last_keep_alive) >= keep_alive_sec:
            jitter_fn(1 if keep_alive_count % 2 == 0 else -1)
            keep_alive_count += 1
            last_keep_alive = time.monotonic()
        sleep_s = min(5, left)
        if keep_alive_sec is not None:
            sleep_s = min(sleep_s, max(0.1, keep_alive_sec - (time.monotonic() - last_keep_alive)))
        time.sleep(sleep_s)
        now = read_point(pid, name, token)
        if time.monotonic() >= deadline:
            raise ValueError("Present stream did not cover the scene before timeout")
        if now < cursor:
            raise ValueError("Present timestamps went backwards")
        cursor = now
    if config_digest() != graphics:
        raise ValueError("Desktop graphics options changed during measurement")
    if identify(pid, name) != token:
        raise ValueError("Selected process or trace was replaced")
    after = collect_codec_evidence(pid, device, expected_plugin_sha256=plugin_sha, **color)
    issues = compare_codec_evidence(before, after)
    if issues:
        raise ValueError("Hardware video evidence changed: " + ", ".join(issues))
    csv = folder / name
    csv.write_bytes(export_trace(pid, name, token))
    metadata = dict(schema_version=1, scene=scene, process="FlightSimulator2024.exe",
                    source="vkd3d-present", api="d3d12", mode="windowed-2d",
                    output_size=[1920, 1080], render_size=[1920, 1080],
                    render_size_source="UserCfg TAA fixed at 100% of native output",
                    frame_generation=False, start_ns=start, end_ns=end, pid=pid,
                    hardware_video={"start": before, "end": after},
                    graphics_sha256=graphics, timestamp_file_sha256=sha(csv.read_bytes()))
    if scene == "c172-runway":
        metadata["aircraft"] = "Cessna 172"
    if keep_alive_sec is not None:
        metadata["input_keep_alive_sec"] = keep_alive_sec
        metadata["input_keep_alive_count"] = keep_alive_count
    settings = folder / "scene.json"
    settings.write_text(json.dumps(metadata, indent=2) + "\n")
    report = fps.analyze(csv, settings, scene=scene)
    (folder / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report["verdict"], json.dumps(report["metrics"]))
    return {"pass": 0, "fail": 1, "unverified": 2}[report["verdict"]]


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int, help="Android PID of the game")
    parser.add_argument("name", help="Current Wine game swapchain CSV basename")
    parser.add_argument("scene", choices=fps.SCENES, help="Scene already verified in the headset")
    parser.add_argument("--gpu-color", action="store_true", help="verify the opt-in raw Vulkan color filter")
    parser.add_argument("--keep-alive-sec", type=int,
                        help="opt-in 1px WM_MOUSEMOVE jitter interval (10..55 s, e.g. 45) to prevent the 60s AFK 10 FPS cap")
    video = parser.add_mutually_exclusive_group()
    video.add_argument("--conversion-trace", action="store_true",
                       help="require the matching hardware plugin with raw pixel format diagnostics")
    video.add_argument("--conversion-meta", action="store_true",
                       help="require the matching hardware plugin with bin-wide converter diagnostics")
    args = parser.parse_args()
    try:
        sys.exit(capture(args.pid, args.name, args.scene, conversion_trace=args.conversion_trace,
                         conversion_meta=args.conversion_meta, gpu_color=args.gpu_color,
                         keep_alive_sec=args.keep_alive_sec))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"No valid benchmark: {exc}\n")
