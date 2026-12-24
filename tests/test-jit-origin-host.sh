#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
if [[ $# != 2 && ( $# != 3 || ${3-} != --scope ) ]]; then
    echo 'Usage: tests/test-jit-origin-host.sh <diagnostic build directory> <isolated host Wine directory> [--scope]' >&2
    exit 2
fi
candidate=$(realpath "$1/fexbuild/Bin/libarm64ecfex.dll")
wine=$(realpath "$2")
mode=${3-}
test -f "$candidate"
test -d "$wine/prefix"
out=$(mktemp -d "$root/build/jit-origin-host.XXXXXXXX")
printf '%s\n' "$out"
cc=${LLVM_MINGW_ROOT:-$root/build/fibers/toolchain}/bin/x86_64-w64-mingw32-clang
flags=(-std=c11 -O2 -Wall -Wextra -Werror -ffreestanding -nostdlib -fno-stack-protector -Wl,--no-insert-timestamp)
"$cc" "${flags[@]}" -DORIGIN_WORKER -shared -Wl,-e,DllMainCRTStartup,--out-implib,"$out/worker.a" \
    tools/aot/jit_origin_probe.c -o "$out/worker.dll"
source=tools/aot/jit_origin_probe.c
if [[ $mode == --scope ]]; then source=tools/aot/jit_scope_probe.c; fi
"$cc" "${flags[@]}" -Wl,-e,entry "$source" "$out/worker.a" -lkernel32 -o "$out/focprobe.exe"

if [[ $mode == --scope ]]; then
    seq 0 4095 | sed 's/.*/STEP(&)/' > "$out/steps.inc"
    "$cc" "${flags[@]}" -fno-unroll-loops -DPROBE_LARGE -I"$out" -Wl,-e,entry \
        tools/aot/focprobe.c -lkernel32 -o "$out/scope-large.exe"
fi
mkdir -m 700 "$out/home"
printf 'foclab:x:%s:%s:FOC lab:%s:/usr/bin/bash\n' "$(id -u)" "$(id -g)" "$out/home" > "$out/passwd"
printf 'foclab:x:%s:\n' "$(id -g)" > "$out/group"
tr -d '-' < /proc/sys/kernel/random/uuid > "$out/machine-id"
cat > "$out/worker.py" <<'PY'
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import sys
import time

from jit_origin import read_snapshot
from run_foc_host import HostTransport

out, candidate, wine = map(Path, sys.argv[1:4])
scope_enabled = sys.argv[4] == "--scope"
state = out / "state"
state.mkdir()
prefix = state / "prefix"
shutil.copytree(wine / "prefix", prefix, symlinks=True)
runtime = state / "runtime"
runtime.mkdir(mode=0o700)
transport = HostTransport(wine, prefix, runtime, 60)
transport.foc_dir.mkdir()
capture_dir = prefix / "drive_c/stratos-xr"
capture_dir.mkdir()
capture = capture_dir / "window-jit-origin-v1.bin"
scope_path = capture_dir / "window-jit-scope-v1.bin"
shutil.copy2(candidate, prefix / "drive_c/windows/system32/libarm64ecfex.dll")
for item in ("focprobe.exe", "worker.dll"):
    shutil.copy2(out / item, transport.foc_dir / item)

environment = {
    "FEX_TSOENABLED": "1", "FEX_VECTORTSOENABLED": "1", "FEX_MEMCPYSETTSOENABLED": "1",
    "FEX_HALFBARRIERTSOENABLED": "0", "FEX_DISKCACHE": "0", "FEX_ENABLECODECACHINGWIP": "0",
}

def run(label, guest=r"C:\foc\focprobe.exe", **options):
    if guest == r"C:\foc\focprobe.exe":
        status, log = transport.run([guest], environment | options)
    else:
        result = transport._invoke([transport.loader, guest], transport.env | environment | options)
        status, log = result.returncode, result.stdout
    (out / f"{label}.log").write_bytes(log)
    if status or log.count(b"JIT-ORIGIN PROBE OK") != 1:
        raise ValueError(f"{label}: self-authored fixture failed")

def coexist():
    shutil.copy2(out / "focprobe.exe", transport.foc_dir / "StratosFexProfileProbe.exe")
    settings = environment | {
        "STRATOS_FEX_JIT_ORIGIN": "1",
        "STRATOS_FEX_PROFILE_STATS": "1",
        "STRATOS_FEX_EXEC_PAGES": "1",
        "STRATOS_ORIGIN_DLL": "1",
    }
    result = transport._invoke(
        [transport.loader, r"C:\foc\StratosFexProfileProbe.exe"], transport.env | settings,
    )
    (out / "coexist.log").write_bytes(result.stdout)
    if result.returncode or result.stdout.count(b"JIT-ORIGIN PROBE OK") != 1:
        raise ValueError("legacy profile coexistence guest failed")
    info = archive("coexist")
    legacy = (capture_dir / "window-profile-stats-v1.bin").read_bytes()
    if len(legacy) != 65536 or len(capture.read_bytes()) != 4096:
        raise ValueError("legacy ProfileStats and JIT-origin did not remain separate")
    (out / "coexist.profile.bin").write_bytes(legacy)
    return info


def archive(label):
    data = capture.read_bytes()
    report = read_snapshot(data)
    if report["state"] != "final" or not report["main_candidate_units_upper_bound"]:
        raise ValueError(f"{label}: expected a finalized nonempty main classification")
    (out / f"{label}.bin").write_bytes(data)
    (out / f"{label}.json").write_text(json.dumps(report, indent=2) + "\n")
    return report

try:
    transport.boot(state / "wineboot.log")
    run("off", STRATOS_ORIGIN_DLL="1")
    if capture.exists() or scope_path.exists():
        raise ValueError("default run created an opt-in capture")
    run("relaxed", STRATOS_FEX_JIT_ORIGIN="1", STRATOS_FEX_JIT_SCOPE="1", STRATOS_ORIGIN_DLL="1", FEX_VECTORTSOENABLED="0")
    if capture.exists() or scope_path.exists():
        raise ValueError("relaxed run created a JIT-origin capture")
    run("exe", STRATOS_FEX_JIT_ORIGIN="1", STRATOS_ORIGIN_DLL="0")
    exe = archive("exe")
    capture.unlink()
    run("dll", STRATOS_FEX_JIT_ORIGIN="1", STRATOS_ORIGIN_DLL="1")
    dll = archive("dll")
    if dll["origins"]["other_image"]["units"] <= exe["origins"]["other_image"]["units"]:
        raise ValueError("guest DLL work did not increase the other-image unit count")
    original = capture.read_bytes()
    run("exclusive", STRATOS_FEX_JIT_ORIGIN="1", STRATOS_ORIGIN_DLL="0")
    if capture.read_bytes() != original:
        raise ValueError("an existing capture was displaced")
    capture.unlink()
    with ThreadPoolExecutor(max_workers=1) as worker:
        child = worker.submit(run, "live", STRATOS_FEX_JIT_ORIGIN="1", STRATOS_ORIGIN_DLL="1", STRATOS_ORIGIN_HOLD="1")
        deadline = time.monotonic() + 4
        live = None
        while not child.done() and time.monotonic() < deadline:
            try:
                data = capture.read_bytes()
                summary = read_snapshot(data, confirmation=capture.read_bytes())
                if summary["state"] == "live" and summary["main_candidate_units_upper_bound"]:
                    live = summary
                    (out / "live.bin").write_bytes(data)
                    break
            except (FileNotFoundError, ValueError):
                pass
            time.sleep(0.01)
        child.result()
    if live is None:
        raise ValueError("no confirmed active capture was observed")
    final = archive("live-final")
    if final["wine_pid"] != live["wine_pid"] or final["total"]["units"] < live["total"]["units"]:
        raise ValueError("live and final captures are not cumulative for one process")
    capture.unlink()
    legacy = coexist()
    if scope_enabled:
        from jit_scope import read_scope

        for name, direct_exit in (("scope", "0"), ("direct-exit", "1")):
            capture.unlink()
            (capture_dir / "window-profile-stats-v1.bin").unlink(missing_ok=True)
            run(name, guest=r"C:\foc\StratosFexProfileProbe.exe",
                STRATOS_FEX_JIT_ORIGIN="1", STRATOS_FEX_JIT_SCOPE="1", STRATOS_ORIGIN_DLL="1",
                STRATOS_FEX_PROFILE_STATS="1", STRATOS_FEX_EXEC_PAGES="1", STRATOS_FEX_JIT_SCOPE_SAMPLE="1",
                STRATOS_SCOPE_DIRECT_EXIT=direct_exit)
            data = scope_path.read_bytes()
            origin_raw = capture.read_bytes()
            is_final = direct_exit == "0"
            summary = read_scope(data, confirmation=None if is_final else scope_path.read_bytes())
            origin = read_snapshot(origin_raw, expected_pid=summary["wine_pid"],
                                   confirmation=None if is_final else capture.read_bytes())
            if summary["state"] != ("final" if is_final else "live") or summary["state"] != origin["state"]:
                raise ValueError("Scope/origin did not preserve the Wine termination callback state")
            if not summary["results"]["compiled"] or not summary["buckets"]["compile_kept"]["ticks"]:
                raise ValueError("Scope did not capture the actual successful compile path")
            if summary["frequency_hz"] != origin["frequency_hz"]:
                raise ValueError("Scope and origin use different counters")
            if not is_final:
                for parse, raw in ((read_scope, data), (read_snapshot, origin_raw)):
                    try:
                        parse(raw)
                    except ValueError:
                        pass
                    else:
                        raise ValueError("ExitProcess proof cannot manufacture a finalized snapshot")
            (out / f"{name}.bin").write_bytes(data)
            (out / f"{name}.origin.bin").write_bytes(origin_raw)
            (out / f"{name}.profile.bin").write_bytes((capture_dir / "window-profile-stats-v1.bin").read_bytes())
            (out / f"{name}.json").write_text(json.dumps(summary, indent=2) + "\n")
            scope_path.unlink()
        # Run identical guest bytes with the same legacy counters in each mode.
        shutil.copy2(out / "scope-large.exe", transport.foc_dir / "StratosFexProfileProbe.exe")
        wide_checks = []
        for order in (("off", "sampled", "full"), ("sampled", "full", "off"), ("full", "off", "sampled")):
            for selected in order:
                legacy_file = capture_dir / "window-profile-stats-v1.bin"
                legacy_file.unlink(missing_ok=True)
                env = {
                    **environment, "STRATOS_FEX_PROFILE_STATS": "1", "STRATOS_FEX_EXEC_PAGES": "1",
                    "STRATOS_FEX_JIT_SCOPE": "0" if selected == "off" else "1",
                    "STRATOS_FEX_JIT_SCOPE_SAMPLE": "1" if selected == "full" else "64",
                }
                start = time.perf_counter_ns()
                run_result = transport._invoke(
                    [transport.loader, r"C:\foc\StratosFexProfileProbe.exe"], transport.env | env,
                )
                wall_ns = time.perf_counter_ns() - start
                if run_result.returncode or b"e273cbb185a828c1" not in run_result.stdout:
                    raise ValueError("Large compiled scope fixture failed")
                record = {"mode": selected, "wall_ns": wall_ns}
                if selected != "off":
                    scope = read_scope(scope_path.read_bytes())
                    if scope["state"] != "final":
                        raise ValueError("Large compiled scope fixture failed to finalize")
                    if selected == "sampled" and (scope["sample_period"] != 64 or not 8 <= scope["calls"] < 256):
                        raise ValueError("Large compiled fixture did not exercise the sampled mode")
                    if selected == "full" and (scope["sample_period"] != 1 or scope["attempts"] < 4097):
                        raise ValueError("Full-scope fixture did not cover its distinct targets")
                    scope_path.unlink()
                    record["scope"] = scope
                elif scope_path.exists():
                    raise ValueError("Disabling the scope still created its output")
                wide_checks.append(record)
        (out / "scope-large.json").write_text(json.dumps(wide_checks, indent=2) + "\n")


finally:
    transport.stop()
print(json.dumps({"exe": exe, "dll": dll, "coexist": legacy}, indent=2))
PY
args=(bwrap --unshare-all --new-session --die-with-parent --clearenv
    --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib /lib64 --dev /dev --dir /dev/shm
    --proc /proc --tmpfs /tmp --tmpfs /run --ro-bind /sys/devices/system/cpu /sys/devices/system/cpu
    --ro-bind "$out/passwd" /etc/passwd --ro-bind "$out/group" /etc/group
    --ro-bind "$out/machine-id" /etc/machine-id --ro-bind "$candidate" "$candidate" --ro-bind "$wine" "$wine"
    --bind "$out" "$out" --chdir "$out" --setenv PATH /usr/bin --setenv PYTHONPATH "$root/scripts"
    --setenv HOME "$out/home")
for script in jit_origin.py jit_scope.py run_foc_host.py; do
    path="$root/scripts/$script"
    args+=(--ro-bind "$path" "$path")
done
"${args[@]}" -- /usr/bin/python3 -B "$out/worker.py" "$out" "$candidate" "$wine" "$mode"

python3 -B - "$out" <<'PYTHON'
import json
from pathlib import Path
import sys

from scripts.fex_profile_device import decode

output = Path(sys.argv[1])
pid = json.loads((output / "coexist.json").read_bytes())["wine_pid"]
report = decode((output / "coexist.profile.bin").read_bytes(), pid, "oryon-10x")
if (output / "scope.json").is_file():
    from scripts.jit_scope import read_scope

    scope = read_scope((output / "scope.bin").read_bytes())
    raw = output / "scope.profile.bin"
    profile = decode(raw.read_bytes(), scope["wine_pid"], "oryon-10x")
    if scope["frequency_hz"] != profile["counter_hz"] or scope["attempts"] != profile["totals"]["jit_attempt"]:
        raise ValueError("Scope and legacy profile did not agree on the clock and attempt count")
    print(f"Scope/legacy attempts agreed, total ticks {scope['ticks']}/{profile['totals']['jit_ticks']}")
if "causes" not in report or "exec_pages" not in report:
    raise ValueError("Existing oryon-10x decoder did not recognize both old extensions")
print("Legacy ProfileStats and private exec-pages decode passed")
PYTHON
