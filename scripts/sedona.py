#!/usr/bin/env python3
"""Load the pinned C172 benchmark through the running Winlator app's SimConnect."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile
import time

if __package__:
    from . import vr
else:
    import vr

TUNING = vr.ROOT.parent / "msfs2024-tuning"
FIXTURE = TUNING / "checkpoints/20261212-183252"
SHA = {
    "scene.FLT": "964f0bfd9057d237b24707da28701307f32e844ab8ef5f7fb3b06d91a5a23030",
    "Weather.WPR": "358f5a456fef583a4d997183ee0ec4bba58fc5e940750f6e644f51773e4bc200",
    "reader.c": "f50e8067ba16217cc4ceded1b7c50fde9fec8fcae0d47507ce739bcf2bbdc528",
    "checkpoint.c": "23b1e9b84d62885dc4393bb652f4eaabbb49220e1558f1e40d4b6d73f6096b94",
}
ACTIONS = ("read", "load", "cockpit")


def verified(path):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA[path.name]:
        raise ValueError(f"Unexpected benchmark revision: {path}")
    return data


def source(action):
    # Reuse the desktop probe's declarations and dispatch loop without editing it.
    if action not in ACTIONS:
        raise ValueError("Unknown action")
    src = verified(TUNING / ("reader.c" if action == "read" else "checkpoint.c")).decode()
    src = src.replace(r"S:\\steamapps", r"C:\\Program Files (x86)\\Steam\\steamapps")
    if action == "read":
        src = src.replace("+ 20000", "+ 6000").replace("deadline = tick + 6000;", "if (frames > 32) break;")
    else:
        # No environment-controlled action or save path in the Android build.
        path, command = (r"C:\\stratos-xr\\sedona\\scene.FLT", "l") if action == "load" else ("43200", "r")
        src = src.replace("static char file[1024], mode[8];",
                          f'static char file[1024]="{path}", mode[8]="{command}";')
        src = src[:src.index("  U length =")] + src[src.index("  H lib ="):]
    return src.replace("void entry(void) {", r'''
API H fopen(const char *, const char *);
API int fprintf(H, const char *, ...);
#define printf(...) fprintf(logfile, __VA_ARGS__)
void entry(void) {
    H logfile = fopen("C:\\stratos-xr\\vr\\direct\\SC_ACTION.txt", "w");
    if (!logfile) ExitProcess(7);
'''.replace("SC_ACTION", "SC" + action))


def build(action):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "probe.c").write_text(source(action))
        for lib, symbols in {
            "kernel32": "LoadLibraryA GetProcAddress GetLastError Sleep ExitProcess GetTickCount64",
            "msvcrt": "fflush fopen fprintf",
        }.items():
            (root / "imports.def").write_text(f"LIBRARY {lib}.dll\nEXPORTS\n" + symbols.replace(" ", "\n") + "\n")
            subprocess.run(["llvm-dlltool", "-m", "i386:x86-64", "-d", "imports.def", "-l", lib+".lib"],
                           cwd=root, check=True)
        subprocess.run(["clang", "-target", "x86_64-pc-windows-msvc", "-O2", "-ffreestanding",
                        "-c", "probe.c", "-o", "probe.obj"], cwd=root, check=True)
        subprocess.run(["lld-link", "/nodefaultlib", "/entry:entry", "/subsystem:console",
                        "/out:probe.exe", "probe.obj", "kernel32.lib", "msvcrt.lib"], cwd=root, check=True)
        return (root / "probe.exe").read_bytes()


GUARD = r'''
test -f "$vr/.stratos-test"
test -f "$vr/.verified-stratos"
pid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {print $1}')
case "$pid" in ''|*[!0-9]*) exit 1;; esac
grep -q libmap_merge_shim.so /proc/$pid/maps
ps -A -o NAME | grep -q 'stratos-xr.*dockhost[.]exe$'
'''


def stage():
    for name in ("scene.FLT", "Weather.WPR"):
        data = verified(FIXTURE / name)
        vr.device(GUARD + f'''
d="$vr/../sedona"
test ! -L "$d"
mkdir -p "$d"
cd "$d"
test ! -L {name}
if ! test -e {name}; then
    tmp=$(mktemp ./scene.XXXXXXXX)
    cat > "$tmp"
    test "$(sha256sum "$tmp" | cut -c1-64)" = {SHA[name]}
    mv "$tmp" {name}
fi
test "$(sha256sum {name} | cut -c1-64)" = {SHA[name]}
''', data)


def run(action, pid):
    binary = build(action)
    name = "SC" + action
    # The process must inherit the app's Wine IPC context. A run-as Wine
    # process can return Open success but never deliver RECV_ID_OPEN.
    check = GUARD + f'test "$pid" = "{pid}"\n'
    packet = vr.packet(name)
    vr.device(check + f'''
cd "$vr/direct"
test ! -L {name}.txt
: > {name}.txt
tmp=$(mktemp ./probe.XXXXXXXX)
cat > "$tmp"
mv "$tmp" {name}.exe
''', binary)
    vr.device(check + "toybox nc -4 -u -q 1 -w 1 127.0.0.1 7946", packet)
    time.sleep(6.5)
    result = vr.device(check + f'cat "$vr/direct/{name}.txt"')
    if action == "read":
        if "connected\n" not in result or "exception " in result:
            raise ValueError("No valid SimConnect session")
        return [line.split(",") for line in result.splitlines() if line.startswith("S,")]
    cmd = "l" if action == "load" else "r"
    if result.strip() != f"SimConnect {cmd} request 0x0":
        raise ValueError(f"Request failed: {result!r}")
    print("Request accepted. Verify scene and camera with read.")


def valid(row, action, in_vr=False):
    if (len(row) != 37 or row[0] != "S" or int(row[2]) <= 0
            or float(row[29]) != 0 or float(row[22]) != int(in_vr)):
        return False
    if action == "load":
        return float(row[9]) == 32 and row[4] == "8"
    if action != "cockpit":
        return False
    return (row[8] == "2857ee6c" and float(row[9]) in (2, 31) and float(row[11]) == 1
            and all(float(row[i]) == 0 for i in (30, 31))
            and float(row[35]) >= 26
            and all(abs(float(row[i]) - ref) <= tol for i, ref, tol in (
                (12, 34.852886, .000002), (13, -111.78309, .000002), (14, 4828.782454, 4),
                (15, 225.589274, .7), (19, 1.000776, 2), (20, 137900, 2000))))


def confirmed(row, in_vr=False):
    return (valid(row, "cockpit", in_vr) and float(row[9]) == 2
            and float(row[32]) == 1 and abs(float(row[21]) - 43200) < 180)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=(*ACTIONS, "verify"))
    parser.add_argument("--vr", action="store_true", help="Require VR for load, cockpit or verify")
    args = parser.parse_args()
    action = args.action
    pid = vr.device(GUARD + 'echo "$pid"').strip()
    if action == "load":
        stage()
    rows = run("read", pid)
    if not rows:
        raise ValueError("No telemetry")
    print(",".join(rows[-1]), flush=True)
    if action == "read":
        return
    if action == "verify":
        if not confirmed(rows[-1], args.vr):
            raise ValueError("Static noon cockpit not confirmed by latest telemetry")
        print("Sedona C172 static cockpit confirmed. VR =", int(args.vr))
        return
    if len(rows) < 6 or not all(valid(row, action, args.vr) for row in rows[-6:]):
        raise ValueError("Scene preconditions not met. No command sent.")
    run(action, pid)


if __name__ == "__main__":
    main()
