#!/usr/bin/env python3
"""Run self-authored PE fixtures in an idle, isolated xuser-4 prefix."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

if __package__:
    from . import vr
else:
    import vr

PACKAGE = "com.winlator.cmod"
REGISTRIES = ("system.reg", "user.reg", "userdef.reg")
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.(?:exe|dll)")
FOLDER_NAME = re.compile(r"aot-mixed\.[A-Za-z0-9]{8}")
BUSY = re.compile(r"wineserver|FlightSimulator|dockhost|hello_xr|prime-.*scheduler", re.I)
WINE = r'''
pkg=$(pm path com.winlator.cmod | sed -n '1s,^package:,,p')
shim=${pkg%/*}/lib/arm64/libmap_merge_shim.so
test -f "$shim"
set +e
env LD_LIBRARY_PATH="$image/usr/lib:/system/lib64" \
    LD_PRELOAD="$image/usr/lib/libandroid-sysvshm.so:$image/usr/lib/libevshim.so:$shim" \
    HOME="$image/home/xuser" USER=xuser TMPDIR="$image/usr/tmp" WINEPREFIX="$image/home/xuser/.wine" \
    PREFIX="$image/usr" PATH="$proton/bin:$image/usr/bin:/system/bin" FONTCONFIG_PATH="$image/usr/etc/fonts" \
    WINEESYNC=1 WINEFSYNC=1 WINEDEBUG=-all,err+module HODLL=libwow64fex.dll \
    ANDROID_SYSVSHM_SERVER="$image/usr/tmp/.sysvshm/SM0" DISPLAY=:0 WINE_NO_DUPLICATE_EXPLORER=1 \
    PROTON_DISABLE_LSTEAMCLIENT=1 FEX_TSOENABLED=1 FEX_VECTORTSOENABLED=1 FEX_MEMCPYSETTSOENABLED=1 FEX_DISKCACHE=0 \
    FEX_HALFBARRIERTSOENABLED=0 "$proton/bin/wine" '''
IDLE = 'test -z "$(pidof wineserver || true)"\n'


def parse_digests(output):
    result = {}
    for line in output.decode("ascii").splitlines():
        digest, filename = line.split()
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Malformed device registry checksum")
        result[Path(filename).name] = digest
    if set(result) != set(REGISTRIES):
        raise ValueError("Incomplete device registry checksum set")
    return result


def program_status(stderr):
    marker = re.search(rb"\nAOT_PROGRAM_EXIT=([0-9]{1,3})\r?\n$", stderr)
    if marker is None:
        return None, stderr
    return int(marker[1]), stderr[:marker.start()]


class Pico:
    def __init__(self, serial):
        self.adb = ["adb", "-s", serial]

    def shell(self, command, *, data=None, check=True, timeout=45):
        return subprocess.run(self.adb + ["shell", "-T", command], input=data,
                              capture_output=True, check=check, timeout=timeout)

    def private(self, command, **options):
        return self.shell(shlex.join(["run-as", PACKAGE, "sh", "-ec", vr.HOME + command]), **options)

    def thermal(self):
        script = Path(__file__).resolve().parents[1] / "tools/android/thermal-snapshot.sh"
        output = self.shell("sh -s", data=script.read_bytes()).stdout.decode()
        return dict(line.split() for line in output.splitlines())

    def verify(self):
        if self.shell("getprop ro.product.model").stdout.strip() != b"B3110":
            raise ValueError("Expected the authorized B3110 headset")
        if not self.shell("getprop ro.serialno").stdout.strip():
            raise ValueError("Cannot verify the hardware serial")
        if BUSY.search(self.shell("ps -A -o NAME").stdout.decode(errors="replace")):
            raise ValueError("Expected the headset and Wine prefix to be idle")
        self.private(IDLE)

    def ready(self, timeout=30):
        deadline = time.monotonic() + timeout
        while self.private(IDLE, check=False).returncode:
            if time.monotonic() >= deadline:
                return False
            time.sleep(1)
        return True

    def digests(self):
        command = "sha256sum " + " ".join(f".wine/{name}" for name in REGISTRIES)
        return parse_digests(self.private(command).stdout)


def thermal_check(pico, stat, phase):
    sample = pico.thermal()
    history = stat["thermal"]
    history.append({"phase": phase, "sample": sample})
    keys = ("cpu5_cap_kHz", "cpu6_cap_kHz")
    if sample.get("status") != "0":
        reason = "thermal status " + sample.get("status", "unknown")
    elif not all(sample.get(k, "").isdigit() and int(sample[k]) > 0 for k in keys):
        reason = "missing CPU frequency caps"
    elif any(sample[k] != history[0]["sample"][k] for k in keys):
        reason = "CPU frequency caps changed"
    else:
        return True
    stat["thermal_rejection"] = f"{phase}: {reason}"
    print("AOT run rejected:", stat["thermal_rejection"], file=sys.stderr)
    return False


def run(pico, fixture, out, *, check_pe, bench_pe, x64_dll, ec_dll, trials):
    if not 1 <= trials <= 3:
        raise ValueError("Expected one to three benchmark trials")
    names = [check_pe, bench_pe, x64_dll, ec_dll]
    if any(not FILE_NAME.fullmatch(name) for name in names) or len(set(names)) != len(names):
        raise ValueError("Expected four distinct PE file names")
    payloads = {name: (fixture / name).read_bytes() for name in names}
    if any(not data.startswith(b"MZ") for data in payloads.values()):
        raise ValueError("Expected locally built PE fixtures")
    pico.verify()
    stat = {"thermal": [], "thermal_ok": False, "programs": [],
            "registry_changed": None, "wine_idle": None, "cleanup": None}
    if not thermal_check(pico, stat, "preflight"):
        return False
    out.mkdir(parents=True, mode=0o700)
    folder = None
    before = None
    try:
        folder = pico.private('cd "$vr/.."\nbasename "$(mktemp -d aot-mixed.XXXXXXXX)"').stdout.decode().strip()
        if not FOLDER_NAME.fullmatch(folder):
            folder = None
            raise ValueError("Device did not create a known test directory")
        for name, data in payloads.items():
            dest = f'"$vr/../{folder}/{name}"'
            result = pico.private(f'cat > {dest}\nsha256sum {dest}', data=data)
            if result.stdout.split()[0].decode() != hashlib.sha256(data).hexdigest():
                raise ValueError(f"Failed to verify staged {name}")

        before = pico.digests()
        registry = out / "registry-digests.json"
        registry.write_text(json.dumps({"before": before}, indent=2) + "\n")
        prefix = f"C:\\stratos-xr\\{folder}\\"
        commands = [("check", [prefix + check_pe, prefix + ec_dll])]
        commands.extend((f"bench-{i}", [prefix + bench_pe, prefix + x64_dll,
                                      prefix + ec_dll, str(i)]) for i in range(1, trials + 1))
        for label, args in commands:
            if not thermal_check(pico, stat, "before-" + label):
                break
            invoke = WINE + shlex.join(args)
            invoke += '\nstatus=$?\nprintf "\\nAOT_PROGRAM_EXIT=%s\\n" "$status" >&2\nexit "$status"'
            result = pico.private(IDLE + invoke, check=False, timeout=130)
            status, stderr = program_status(result.stderr)
            (out / f"{label}.stdout").write_bytes(result.stdout)
            (out / f"{label}.stderr").write_bytes(stderr)
            stat["programs"].append({"name": label, "exit_code": status,
                                     "adb_exit_code": result.returncode})
            if not thermal_check(pico, stat, "after-" + label):
                break
            if status != 0 or result.returncode != 0 or not pico.ready():
                break
        else:
            stat["thermal_ok"] = True
    finally:
        try:
            stat["wine_idle"] = pico.ready()
            if stat["wine_idle"] and before is not None:
                after = pico.digests()
                stat["registry_changed"] = [name for name in REGISTRIES if before[name] != after[name]]
                registry.write_text(json.dumps({"before": before, "after": after}, indent=2) + "\n")
        finally:
            try:
                if folder and stat["wine_idle"]:
                    command = f'cd "$vr/../{folder}"\nrm -f ' + " ".join(names)
                    command += f'\ncd ..\nrmdir {folder}\ntest ! -e {folder}'
                    stat["cleanup"] = pico.private(command, check=False).returncode == 0
            finally:
                (out / "status.json").write_text(json.dumps(stat, indent=2) + "\n")
    return (stat["thermal_ok"] and len(stat["programs"]) == trials + 1
            and all(item["exit_code"] == item["adb_exit_code"] == 0 for item in stat["programs"])
            and stat["wine_idle"] and stat["cleanup"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--check-pe", default="check-mixed-x64.exe")
    parser.add_argument("--bench-pe", default="bench-mixed-x64.exe")
    parser.add_argument("--x64-dll", default="aot-leaf-x64.dll")
    parser.add_argument("--ec-dll", default="aot-leaf-arm64ec.dll")
    parser.add_argument("--trials", type=int, choices=range(1, 4), default=3)
    opts = parser.parse_args(argv)
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial:
        parser.error("Set ANDROID_SERIAL to the authorized headset")
    return 0 if run(Pico(serial), opts.fixture, opts.output,
                    check_pe=opts.check_pe, bench_pe=opts.bench_pe, x64_dll=opts.x64_dll,
                    ec_dll=opts.ec_dll, trials=opts.trials) else 1


if __name__ == "__main__":
    raise SystemExit(main())
