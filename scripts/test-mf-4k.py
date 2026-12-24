#!/usr/bin/env python3
"""Run the hardware-only 4K synthetic SourceReader comparison, or replay its logs."""
import argparse
import hashlib
from pathlib import Path
import re
import shlex
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "tools/media/mf4k"
BASE = "files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr"
MODULES = ("coreelements app playback isomp4 typefindfunctions videoparsersbad "
           "videoconvertscale debug deinterlace videofilter asf audioconvert "
           "audioresample audioparsers").split()
CASES = ("diag-a", "diag-b", "timed-a1", "timed-b1", "timed-b2", "timed-a2")
FILES = ("MF4KProbe.exe", "sample.mp4", "libgstmf4kcaps.so", "inside.sh", "run-strict.sh")
COMPONENT = "c2.qti.avc.decoder"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def guard():
    audio = ROOT / "build/gst-audio-only"
    artifacts = {"audit": audio / "strict-check",
                 "plugins/libgststratos.so": ROOT / "build/gst-stratos/profile/libgststratos.so",
                 "plugins/libgststratosavaudio.so": audio / "libgststratosavaudio.so"}
    for name in MODULES:
        filename = f"libgst{name}.so"
        artifacts[f"plugins/{filename}"] = audio / "profile" / filename
    hashes = {}
    for target, path in artifacts.items():
        data = path.read_bytes()
        if data[:6] != b"\x7fELF\x02\x01" or data[18:20] != b"\xb7\x00":
            raise ValueError(f"Expected Android ARM64 artifact at {path}")
        hashes[target] = sha(data)
    commands = [f'verify "$profile/{name}" {digest}' for name, digest in hashes.items()]
    script = (SRC / "device.sh").read_text()
    marker = 'die "missing profile digests"'
    if script.count(marker) != 1:
        raise ValueError("Missing profile checksum guard")
    return script.replace(marker, "\n".join(commands)), hashes


def private(script, *args, data=None, log=None):
    # Use stdin for the longer preflight to avoid truncation by the shell service.
    if data is None:
        invocation, data = ["-es", *args], script.encode()
    else:
        invocation = ["-ec", script, "mf4k", *args]
    command = shlex.join(["run-as", "com.winlator.cmod", "sh", *invocation])
    return subprocess.run(["adb", "shell", "-T", command], input=data, check=True, timeout=75,
                          stdout=log or subprocess.PIPE, stderr=subprocess.STDOUT if log else None).stdout


def stage(profile, proton):
    if not re.fullmatch(r"hwavc\.[A-Za-z0-9]{6}", profile):
        raise ValueError("Expected an explicit xuser-4 profile basename hwavc.XXXXXX")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", proton):
        raise ValueError("Expected a Proton directory basename")
    checks, hashes = guard()
    folder = Path(subprocess.check_output([ROOT / "scripts/build-mf-4k.sh"], text=True).strip())
    print(f"Local results {folder}", flush=True)
    (folder / "profile.sha256").write_text("".join(f"{v}  {k}\n" for k, v in hashes.items()))
    manifest = (folder / "manifest.sha256").read_bytes()
    if manifest != "".join(f"{sha((folder / f).read_bytes())}  {f}\n" for f in FILES).encode():
        raise ValueError("Invalid probe bundle")
    token = private(checks, profile, "prepare").decode().strip()
    if not re.fullmatch(r"\d+ mfprobe\.[A-Za-z0-9]{6}", token):
        raise ValueError("Unexpected private working directory")
    server, area = token.split()
    print(f"Private probe directory {area}", flush=True)
    for name in (*FILES, "manifest.sha256"):
        data = (folder / name).read_bytes()
        private(f'''set -euC
umask 077
test ! -L {BASE}/{area}
cd {BASE}/{area}
cat > {name}
test "$(sha256sum {name} | cut -c1-64)" = {sha(data)}''', data=data)

    def run(case, fmt, test, *, pool=None):
        if not re.fullmatch("[a-z0-9-]+", case) or pool is not None and type(pool) is not bool:
            raise ValueError("Invalid MF test selection")
        (folder / case).mkdir()
        with (folder / case / "run.log").open("xb") as log:
            private(checks, profile, server, area, sha(manifest), case, proton, fmt, test,
                    str(int(bool(pool))), str(int(pool is not None)), log=log)
    return folder, run


def hardware(lines):
    # Require the open, output and final EOS on the same PID and element.
    state = {}
    for line in lines:
        event = re.match(r"^\S+\s+(\d+)\s+.*stratoscodec .*<(stratos\d+)> hardware-(\S+) component=(\S+) (.*)$", line)
        if not event:
            continue
        pid, element, kind, component, detail = event.groups()
        key = (pid, element)
        if component != COMPONENT:
            raise ValueError("Unexpected hardware component")
        if kind == "open":
            state[key] = 1 if detail == "input=3840x2160" else 0
        elif kind == "output" and state.get(key):
            if not detail.startswith("size=3840x2160 format=NV12 standard=1 range=2 transfer=3 "):
                raise ValueError("Unexpected hardware layout or color metadata")
            state[key] = 2
        elif kind == "eos" and state.get(key) == 2 and detail == "total=180":
            return key
    raise ValueError("No complete Qualcomm AVC stream")


def validate(path, fmt, test):
    text = path.read_text(errors="replace")
    lines = text.splitlines()
    phase = f"mf4k phase=read format={fmt} mode=direct test={test}"
    audit = "Strict AVC factory=stratosh264dec explicit_software_video=absent "
    if (sum(line.startswith(audit) for line in lines) != (2 if test == "hash" else 1)
            or lines.count(phase) != 1 or lines.count("mf4k result=00000000 step=complete") != 1
            or not re.search(rf"^media-type stage=reader .*side=out format={fmt} .*size=3840x2160\b", text, re.M)):
        raise ValueError(f"{path.parent.name} missing registry, output type or completion")
    begin = lines.index(phase)
    end = lines.index("mf4k result=00000000 step=complete")
    pid, element = hardware(lines[begin + 1:end])
    for observed in re.findall(r"^thread-snapshot phase=\w+ unix_pid=(\d+)", text, re.M):
        if observed not in ("0", pid):
            raise ValueError("Hardware output belongs to another process")
    rows = re.findall(r"^mf4k frames=180 eos=1 first_pts=(\d+) read_wall_ms=(\d+) "
                      r"wine_process_cpu_us=(\d+|unavailable)$", text, re.M)
    if len(rows) != 1:
        raise ValueError("Missing complete 180-frame result")
    first, wall, cpu = rows[0]
    pixels = re.findall(r"^fingerprint frame=(\d+) pts=(\d+) layout=YUV420 fnv64=([0-9a-f]{16})$", text, re.M)
    if test == "hash":
        if not any(line.startswith(f"mf4k-pad pid={pid} ") and
                   f"factory=stratosh264dec element={element} pad=src direction=out " in line and
                   "format=(string)NV12, width=(int)3840, height=(int)2160" in line and
                   "colorimetry=(string)bt709" in line for line in lines):
            raise ValueError("Missing negotiated 4K hardware output caps")
        if len(pixels) != 180 or any(int(i) != n or abs(int(pts) - int(first) - n*10000000//30) > 10
                                    for n, (i, pts, _) in enumerate(pixels)):
            raise ValueError("Missing or mistimed 4K fingerprints")
    elif pixels or "mf4k-pad " in text:
        raise ValueError("Diagnostic work in timing run")
    snapshots = re.findall(r"^thread-snapshot phase=(begin|end) unix_pid=\d+ accessible_threads=\d+$", text, re.M)
    return pixels, int(first), int(wall), int(cpu) / 1000 if cpu.isdecimal() else None, snapshots == ["begin", "end"]


def compare(folder, run=None):
    times = {"NV12": [], "I420": []}
    reference = origin = None
    for case in CASES:
        fmt = "NV12" if "-a" in case else "I420"
        test = "hash" if case.startswith("diag") else "metrics"
        if run:
            run(case, fmt, test)
        pixels, first, wall, cpu, threads = validate(folder / case / "run.log", fmt, test)
        if origin is None:
            origin = first
        if first != origin:
            raise ValueError("Starting timestamps differ")
        if test == "hash":
            if reference is None:
                reference = pixels
            elif pixels != reference:
                raise ValueError("YUV fingerprints or PTS differ, stopping before ABBA timing")
            else:
                print("PASS 180 normalized YUV fingerprints and PTS match")
        else:
            times[fmt].append((wall, cpu))
            print(f"{case} {fmt} wall_ms={wall} process_cpu_ms={cpu if cpu is not None else 'unavailable'} "
                  f"thread_snapshots={'available' if threads else 'unavailable'}")
    for fmt, values in times.items():
        wall, cpu = zip(*values)
        avg = statistics.mean(cpu) if None not in cpu else "unavailable"
        print(f"{fmt} mean_wall_ms={statistics.mean(wall)} mean_process_cpu_ms={avg}")


def compare_pool(folder, run=None):
    """Same format and PE in both arms. Confirm reuse before timing."""
    reference = origin = None
    results = {False: [], True: []}
    for case in CASES:
        enabled = "-b" in case
        test = "hash" if case.startswith("diag") else "metrics"
        if run:
            run(case, "NV12", test, pool=enabled)
        path = folder / case / "run.log"
        pixels, first, wall, cpu, _ = validate(path, "NV12", test)
        reports = re.findall(r"stratos-mf-pool v=1 length=(\d+) hits=(\d+) misses=(\d+) evict=(\d+) closed=([01])",
                             path.read_text(errors="replace"))
        if enabled:
            ended = [(int(h), int(m)) for length, h, m, _, closed in reports
                     if length == "12441600" and closed == "1"]
            if len(ended) != 1 or sum(ended[0]) != 180 or min(ended[0]) <= 0:
                raise ValueError(f"{case} lacks confirmed reuse of 180 buffers: {ended}")
        elif reports:
            raise ValueError(f"{case} unexpectedly activated pool")
        if reference is None:
            reference, origin = pixels, first
        if origin != first or (test == "hash" and pixels != reference):
            raise ValueError("NV12 pixels or timestamps changed")
        if test == "metrics":
            results[enabled].append((wall, cpu))
        print(f"{case} pool={int(enabled)} fingerprints={len(pixels)} wall_ms={wall} "
              f"process_cpu_ms={cpu} hits_misses={ended[0] if enabled else None}", flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--profile", help="Existing private hwavc.XXXXXX basename. Builds and runs on the selected device.")
    mode.add_argument("--summarize", type=Path, help="Only check existing local logs, without ADB.")
    parser.add_argument("--proton", default="11.0-2-arm64ec-7", help="Winlator Proton directory basename")
    parser.add_argument("--pool", action="store_true", help="Check NV12 with the media pool off/on, followed by ABBA")
    args = parser.parse_args()
    runner = compare_pool if args.pool else compare
    if args.profile:
        runner(*stage(args.profile, args.proton))
    else:
        runner(args.summarize)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.SubprocessError):
            sys.exit("Private probe failed or timed out. Check the current case log and idle session.")
        sys.exit(str(exc))
