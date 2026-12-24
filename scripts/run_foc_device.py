#!/usr/bin/env python3
"""Run the StratosXR FOC probe in a disposable B3110 Wine prefix."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys

if __package__:
    from . import run_aot_device as aot
else:
    import run_aot_device as aot


_TRIAL = re.compile(r"foc-probe\.[A-Za-z0-9]{8}")
_CACHE = re.compile(r"focprobe\.exe-[a-f0-9]{16}-[a-f0-9]{16}")
_READY_MAP = re.compile(r"C:\\foc\\data\\codemap\\ready\\focprobe\.exe-[a-f0-9]{16}")
_MAX_CACHE_BYTES = 64 * 1024 * 1024
_CLOCK_BINARY = Path(__file__).resolve().parents[1] / "build/foc-clock/foc-clock"
_PROBE = r"C:\foc\focprobe.exe"
_FOC = r"C:\foc\FEXOfflineCompiler64.exe"
# PE modules from the isolated host Wine build, copied unchanged from the
# matching device Proton distribution. No files come from the active prefix.
_WINE_PE_FILES = """
ntdll.dll kernel32.dll kernelbase.dll ucrtbase.dll msvcrt.dll advapi32.dll
sechost.dll rpcrt4.dll user32.dll win32u.dll gdi32.dll imm32.dll setupapi.dll
ws2_32.dll shell32.dll wow64.dll wow64win.dll combase.dll ole32.dll oleaut32.dll
shcore.dll shlwapi.dll crypt32.dll version.dll bcrypt.dll msvcp140.dll
apisetschema.dll wininet.dll comctl32.dll wintrust.dll winspool.drv winhttp.dll
cfgmgr32.dll winmm.dll psapi.dll winebus.sys netapi32.dll dnsapi.dll iphlpapi.dll
msv1_0.dll ntoskrnl.exe mswsock.dll coml2.dll cryptbase.dll userenv.dll
powrprof.dll msasn1.dll msacm32.dll dinput8.dll msimg32.dll dhcpcsvc.dll mpr.dll
oleacc.dll comdlg32.dll windowscodecs.dll mountmgr.sys wineboot.exe cmd.exe
services.exe winedevice.exe winepath.exe explorer.exe rundll32.exe
""".split()
_ENV_VALUES = {
    "FEX_ENABLECODECACHINGWIP": {"0", "1"},
    "FEX_DISKCACHE": {"0", "1"},
    "FEX_SILENTLOG": {"0"},
    "FEX_TSOENABLED": {"1"},
    "FEX_VECTORTSOENABLED": {"1"},
    "FEX_MEMCPYSETTSOENABLED": {"1"},
    "FEX_HALFBARRIERTSOENABLED": {"0"},
    "FEX_MAXINST": {"500", "400"},
    "FEX_MULTIBLOCK": {"1"},
    "FEX_ENABLECODECACHEVALIDATION": {"0", "1"},
    "FEX_APP_CACHE_LOCATION": {"C:\\foc\\data\\"},
    "FEX_APP_CONFIG_LOCATION": {"C:\\foc\\cfg\\"},
    "FEX_APP_DATA_LOCATION": {"C:\\foc\\data\\"},
    "STRATOS_FEX_AOT_PROBE": {"1"},
    "STRATOS_FEX_REPLAY_MAIN": {"1"},
    "STRATOS_FOC_PRIME": {"1"},
}

# Start from the known Android loader environment, with private write destinations.
_WINE_SETUP = r'''
pkg=$(pm path com.winlator.cmod | sed -n '1s,^package:,,p')
shim=${pkg%/*}/lib/arm64/libmap_merge_shim.so
test -n "$pkg"
test -f "$shim"
trial="$(pwd -P)/$trial"
cd "$trial/home"
wine_launch() {
    clock=$1
    shift
    if test -n "$clock"; then
        unset LD_PRELOAD LD_LIBRARY_PATH
    fi
    exec ${clock:+"$clock"} /system/bin/env -i LD_LIBRARY_PATH="$image/usr/lib:/system/lib64" \
        LD_PRELOAD="$image/usr/lib/libandroid-sysvshm.so:$image/usr/lib/libevshim.so:$shim" \
        HOME="$trial/home" USER=xuser TMPDIR="$trial/tmp" WINEPREFIX="$trial/prefix" \
        XDG_CONFIG_HOME="$trial/home/config" XDG_CACHE_HOME="$trial/home/cache" \
        XDG_DATA_HOME="$trial/home/data" XDG_RUNTIME_DIR="$trial/run" \
        PREFIX="$image/usr" PATH="$proton/bin:$image/usr/bin:/system/bin" \
        FONTCONFIG_PATH="$image/usr/etc/fonts" WINESERVER="$proton/bin/wineserver" \
        WINEARCH=win64 WINEESYNC=1 WINEFSYNC=1 WINEDEBUG=-all,err+module,err+seh \
        HODLL=libwow64fex.dll ANDROID_SYSVSHM_SERVER="$image/usr/tmp/.sysvshm/SM0" \
        WINE_NO_DUPLICATE_EXPLORER=1 WINEDLLOVERRIDES='mscoree,mshtml=' \
        PROTON_DISABLE_LSTEAMCLIENT=1 FEX_TSOENABLED=1 FEX_VECTORTSOENABLED=1 \
        FEX_MEMCPYSETTSOENABLED=1 FEX_HALFBARRIERTSOENABLED=0 FEX_DISKCACHE=0 "$@"
}
wine_exec() { wine_launch "" "$@"; }
wine_env() (wine_exec "$@")
wine_timed_env() (wine_launch "$trial/foc-clock" "$@")
'''
_SERVER = r'''
server_matches() {
    read -r server_pid server_start < "$trial/.server" || return 1
    case "$server_pid" in ""|*[!0-9]*) return 1;; esac
    case "$server_start" in ""|*[!0-9]*) return 1;; esac
    test "$(pidof wineserver || true)" = "$server_pid" || return 1
    test "$(awk '{print $22}' "/proc/$server_pid/stat")" = "$server_start"
}
'''
_PROGRAM_EXIT = re.compile(rb"\nFOC_PROGRAM_EXIT=([0-9]{1,3})\r?\n\Z")
_PROBE_TIME = re.compile(
    rb"\nFOC_NATIVE_TIME=([0-9]{1,3}),([0-9]{1,19}),([0-9]{1,19}),([0-9]{1,19})"
    rb"(?:,([0-9]{1,19}),([0-9]{1,19}),([0-9]{1,19}))?\r?\n\Z"
)


def _clock_payload() -> bytes:
    try:
        data = _CLOCK_BINARY.read_bytes()
    except FileNotFoundError as error:
        raise ValueError("Build the Android timer with scripts/build-foc-clock.sh before measuring") from error
    if not 64 <= len(data) <= 1024 * 1024 or data[:6] != b"\x7fELF\x02\x01" or data[18:20] != b"\xb7\x00":
        raise ValueError("Expected the built AArch64 Android FOC clock")
    return data


def _elapsed_time(stderr: bytes, status: int) -> tuple[bytes, dict[str, int]]:
    match = _PROBE_TIME.search(stderr)
    if match is None or stderr.count(b"FOC_NATIVE_TIME=") != 1:
        raise ValueError("Device did not report one complete native time marker")
    timer_status, elapsed_ns, user_ns, system_ns = map(int, match.groups()[:4])
    if timer_status != status or not 0 < elapsed_ns <= 110_000_000_000:
        raise ValueError("Native timer status or elapsed time is invalid")
    timing = {"elapsed_ns": elapsed_ns, "user_ns": user_ns, "system_ns": system_ns}
    if match[5] is not None:
        timing.update(zip(("max_rss_kib", "minor_faults", "major_faults"), map(int, match.groups()[4:]), strict=True))
    return stderr[:match.start()], timing


class DeviceTransport:
    def __init__(self, pico, *, partial=False):
        self.pico = pico
        self.partial = partial
        self.folder = None
        self.token = secrets.token_hex(24)
        self.thermal = {"thermal": []}
        self.failure_output = b""
        self.timing_cpu = []

    def sample(self, phase):
        try:
            sample = self.pico.thermal()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise ValueError(f"Could not verify device temperature and wakefulness during {phase}") from error
        checks = self.thermal["thermal"]
        if sample.get("wakefulness") != "Awake":
            checks.append({"phase": phase, "sample": sample})
            raise ValueError(f"Headset must be awake during {phase}")
        if not aot.thermal_check(_FixedThermalSample(sample), self.thermal, phase):
            raise ValueError(self.thermal["thermal_rejection"])

    def _owned(self):
        if self.folder is None:
            raise ValueError("FOC trial has no verified device directory")
        return (
            f"trial={self.folder}\n"
            'test -d "$trial"\ntest ! -L "$trial"\n'
            'test -f "$trial/.foc-owner"\ntest ! -L "$trial/.foc-owner"\n'
            f'test "$(cat "$trial/.foc-owner")" = {self.token}\n'
        )

    def _create_prefix(self):
        modules = " ".join(_WINE_PE_FILES)
        preflight = self.pico.private(f'''
wine_pe="$proton/lib/wine/aarch64-windows"
for name in {modules}; do
    if ! test -f "$wine_pe/$name" || ! test -r "$wine_pe/$name"; then
        printf '%s\\n' "$name"
    fi
done
''')
        missing = preflight.stdout.decode("ascii").splitlines()
        if missing:
            if not all(name in _WINE_PE_FILES for name in missing):
                raise ValueError("Unexpected Wine PE preflight output")
            raise ValueError("Missing device Wine PE files: " + ", ".join(missing))
        result = self.pico.private(
            aot.IDLE + 'trial=$(mktemp -d foc-probe.XXXXXXXX)\n'
            f'printf "%s\\n" {self.token} > "$trial/.foc-owner"\n'
            'printf "%s\\n" "$trial"\n'
        )
        folder = result.stdout.decode("ascii").strip()
        if not _TRIAL.fullmatch(folder):
            raise ValueError("Device did not return the new FOC trial directory")
        self.folder = folder
        self.pico.private(self._owned() + r'''
prefix="$trial/prefix"
system="$prefix/drive_c/windows/system32"
mkdir -p "$system" "$prefix/dosdevices" "$prefix/drive_c/foc/data" \
    "$prefix/drive_c/foc/cfg" "$trial/home" "$trial/tmp" "$trial/run"
ln -s ../drive_c "$prefix/dosdevices/c:"
printf 'disable\n' > "$prefix/.update-timestamp"
wine_pe="$proton/lib/wine/aarch64-windows"
for name in ''' + modules + r'''; do
    test -f "$wine_pe/$name"
    cp "$wine_pe/$name" "$system/$name"
done
''')
    def stage(self, payloads, clock=None):
        self._create_prefix()
        self._put("windows/system32/libarm64ecfex.dll", payloads["libarm64ecfex.dll"])
        self._put("foc/FEXOfflineCompiler64.exe", payloads["FEXOfflineCompiler64.exe"])
        if clock is not None:
            self._put_trial("foc-clock", clock, executable=True)

    def _put(self, windows_relative, data):
        self._put_trial("prefix/drive_c/" + windows_relative, data)

    def _put_trial(self, relative, data, *, executable=False):
        permission = 'chmod 700 "$new"\n' if executable else ""
        digest = hashlib.sha256(data).hexdigest()
        result = self.pico.private(self._owned() + f'''
test ! -e "$trial/.wine-session"
target="$trial/{relative}"
new=$(mktemp "$target.upload.XXXXXXXX")
trap 'rm -f "$new"' EXIT
cat > "$new"
set -- $(sha256sum "$new")
test "$1" = {digest}
{permission}mv -f "$new" "$target"
printf '%s\\n' "$1"
''', data=data)
        if result.stdout.strip() != digest.encode():
            raise ValueError("Staged FOC payload digest mismatch")

    def put_probe(self, data):
        self._put("foc/focprobe.exe", data)

    def boot(self):
        self.sample("before-server")
        self.pico.private(self._owned() + aot.IDLE + _WINE_SETUP + _SERVER + r'''
mkdir "$trial/.wine-session"
test ! -e "$trial/.server"
(wine_exec "$proton/bin/wineserver" -f -p120) </dev/null >"$trial/wineserver.log" 2>&1 &
server_pid=$!
server_start=$(awk '{print $22}' "/proc/$server_pid/stat")
printf '%s %s\n' "$server_pid" "$server_start" > "$trial/.server"
attempt=0
until server_matches; do
    attempt=$((attempt+1))
    test "$attempt" -lt 20
    sleep 1
done
rmdir "$trial/.wine-session"
''')
        self.sample("after-server")
        status, output, _ = self._invoke([r"C:\windows\system32\wineboot.exe"], {}, "wineboot")
        if status == 0:
            self.pico.private(self._owned() + r'''
prefix="$trial/prefix"
test "$(readlink "$prefix/dosdevices/c:")" = ../drive_c
test ! -e "$prefix/dosdevices/z:"
test ! -L "$prefix/dosdevices/z:"
test "$(cat "$prefix/.update-timestamp")" = disable
''')
        return status, output

    def run(self, args, env):
        if args == [_PROBE]:
            label = "probe"
        elif args in ([_FOC], [_FOC, "process-all", "--main-only", "focprobe.exe"]):
            label = "foc"
        elif len(args) == 4 and args[:3] == [_FOC, "generate", "--guest-x64-main"] and _READY_MAP.fullmatch(args[3]):
            label = "generate"
        else:
            raise ValueError("Unexpected FOC probe command")
        status, output, _ = self._invoke(args, env, label)
        return status, output

    def timed_probe(self, env: dict[str, str]) -> tuple[int, bytes, int]:
        mode = env.get("FEX_DISKCACHE"), env.get("FEX_ENABLECODECACHINGWIP")
        if (mode not in {("0", "0"), ("1", "0"), ("0", "1")}
                or env.get("FEX_SILENTLOG") != "1" or env.get("STRATOS_FEX_AOT_PROBE") != "0"
                or "STRATOS_FOC_PRIME" in env or env.get("FEX_ENABLECODECACHEVALIDATION", "0") != "0"):
            raise ValueError("Expected one quiet FOC timing mode")
        status, output, elapsed_ns = self._invoke([_PROBE], env, "timed-probe", timed=True)
        if elapsed_ns is None:
            raise ValueError("Device probe time is missing")
        return status, output, elapsed_ns

    def _allowed_environment(self, args, env, timed):
        allowed = _ENV_VALUES if not timed else {
            **_ENV_VALUES, "FEX_SILENTLOG": {"1"}, "STRATOS_FEX_AOT_PROBE": {"0"},
        }
        if self.partial and not timed and args == [_PROBE] and env.get("FEX_DISKCACHE") == "0":
            allowed = {**allowed, "STRATOS_FOC_HALF": {"1"}}
        return allowed

    def _invoke(self, args, env, label, *, timed=False):
        allowed = self._allowed_environment(args, env, timed)
        if any(key not in allowed or value not in allowed[key] for key, value in env.items()):
            raise ValueError("Unsupported FOC device environment")
        if "STRATOS_FEX_REPLAY_MAIN" in env and env.get("FEX_ENABLECODECACHINGWIP") != "1":
            raise ValueError("Main-only replay requires offline code caching")
        self.sample(f"before-{label}")
        options = shlex.join([f"{key}={value}" for key, value in sorted(env.items())])
        launcher = "wine_timed_env" if timed else "wine_env"
        command = self._owned() + _WINE_SETUP + _SERVER + r'''
server_matches
client=$(mktemp -d "$trial/client.XXXXXXXX")
basename "$client" > "$trial/.client-output"
program_status=0
mkdir "$trial/.wine-session"
trap 'rmdir "$trial/.wine-session"' EXIT
''' + f'''
{launcher} {options} "$proton/bin/wine" {shlex.join(args)} </dev/null >"$client/stdout" 2>"$client/stderr" || program_status=$?
''' + r'''
server_matches
cat "$client/stdout"
cat "$client/stderr" >&2
trap - EXIT
rmdir "$trial/.wine-session"
printf '\nFOC_PROGRAM_EXIT=%s\n' "$program_status" >&2
exit "$program_status"
'''
        try:
            result = self.pico.private(command, check=False, timeout=110)
        except (OSError, subprocess.SubprocessError) as error:
            if isinstance(error, subprocess.TimeoutExpired):
                self.failure_output = (error.stdout or b"") + (error.stderr or b"")
            self.failure_output += self._client_diagnostics()
            raise ValueError(f"FOC device transport failed during {label}") from error
        finally:
            self.sample(f"after-{label}")
        marker = _PROGRAM_EXIT.search(result.stderr)
        if marker is None or int(marker[1]) != result.returncode:
            self.failure_output = result.stdout + result.stderr
            raise ValueError("Wine program exit and device shell exit could not be reconciled")
        stderr = result.stderr[:marker.start()]
        elapsed_ns = None
        if timed:
            try:
                stderr, timing = _elapsed_time(stderr, result.returncode)
                if "max_rss_kib" not in timing:
                    raise ValueError("Current native timer must report complete memory accounting")
                mode = ("main" if env.get("STRATOS_FEX_REPLAY_MAIN") == "1" else
                        "offline" if env.get("FEX_ENABLECODECACHINGWIP") == "1" else
                        "disk" if env.get("FEX_DISKCACHE") == "1" else "jit")
                timing.update(sample=len(self.timing_cpu) + 1, mode=mode)
                self.timing_cpu.append(timing)
                elapsed_ns = timing["elapsed_ns"]
            except ValueError:
                self.failure_output = result.stdout + result.stderr
                raise
        return result.returncode, result.stdout + stderr, elapsed_ns

    def _client_diagnostics(self):
        try:
            result = self.pico.private(self._owned() + r'''
client=$(cat "$trial/.client-output")
printf '%s\n' "$client" | grep -Eq '^client\.[A-Za-z0-9]{8}$'
client="$trial/$client"
test -d "$client"
test ! -L "$client"
for stream in stdout stderr; do
    input="$client/$stream"
    if test -f "$input" && test ! -L "$input"; then
        tail -c 65536 "$input"
    fi
done
''', timeout=10)
        except (OSError, ValueError, subprocess.SubprocessError):
            return b""
        return result.stdout

    def read_cache(self, filename):
        if not _CACHE.fullmatch(filename):
            raise ValueError("Unexpected FOC cache filename")
        result = self.pico.private(self._owned() + f'''
test ! -e "$trial/.wine-session"
cache="$trial/prefix/drive_c/foc/data/cache/{filename}"
test -f "$cache"
test ! -L "$cache"
test "$(wc -c < "$cache")" -le {_MAX_CACHE_BYTES}
cat "$cache"
''')
        if len(result.stdout) > _MAX_CACHE_BYTES:
            raise ValueError("FOC cache exceeds probe bounds")
        return result.stdout

    def codemap_snapshot(self) -> bytes:
        try:
            result = self.pico.private(self._owned() + r'''
test ! -e "$trial/.wine-session"
directory="$trial/prefix/drive_c/foc/data/codemap"
test ! -L "$directory"
if test ! -e "$directory"; then exit 0; fi
test -d "$directory"
cd "$directory"
LC_ALL=C
export LC_ALL
find . -name '*.bin' -exec sh -ec '
    for entry do
        test -f "$entry"
        test ! -L "$entry"
        sha256sum "$entry"
    done
' sh {} +
''')
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("Could not read the private FOC code-map snapshot") from error
        entries = []
        for line in result.stdout.splitlines():
            match = re.fullmatch(rb"([a-f0-9]{64})  \./(.+\.bin)", line)
            if not match:
                raise ValueError("Malformed private FOC code-map snapshot")
            entries.append((match[2], match[1]))
        return b"".join(digest + b"  " + name + b"\n" for name, digest in sorted(entries))

    def _partial_paths(self):
        if not self.partial:
            raise ValueError("Code-map backup is reserved for the partial fixture")
        return self._owned() + r'''
test ! -e "$trial/.wine-session"
map_root="$trial/prefix/drive_c/foc/data/codemap"
test ! -L "$map_root"
pending="$map_root/new"
backup="$trial/partial-code-map"
test -d "$pending"
test ! -L "$pending"
'''

    def backup_pending_codemap(self):
        self.pico.private(self._partial_paths() + r'''
set -- "$pending"/focprobe.exe-*.bin
test "$#" -eq 1
test -f "$1"
test ! -L "$1"
name=$(basename "$1")
printf '%s\n' "$name" | grep -Eq '^focprobe\.exe-[a-f0-9]{16}\.[0-9]+\.bin$'
mkdir "$backup"
cp "$1" "$backup/$name"
''')

    def restore_pending_codemap(self):
        self.pico.private(self._partial_paths() + r'''
test -d "$backup"
test ! -L "$backup"
set -- "$backup"/focprobe.exe-*.bin
test "$#" -eq 1
test -f "$1"
test ! -L "$1"
name=$(basename "$1")
printf '%s\n' "$name" | grep -Eq '^focprobe\.exe-[a-f0-9]{16}\.[0-9]+\.bin$'
target="$pending/$name"
test ! -L "$target"
if test -e "$target"; then
    test -f "$target"
    cmp -s "$1" "$target"
    exit 0
fi
temporary=$(mktemp "$pending/.partial-restore.XXXXXXXX")
trap 'rm -f "$temporary"' EXIT
cp "$1" "$temporary"
mv "$temporary" "$target"
''')

    def registry_digests(self):
        command = "sha256sum " + " ".join(f".wine/{name}" for name in aot.REGISTRIES)
        return aot.parse_digests(self.pico.private(aot.IDLE + command).stdout)

    def stop(self):
        if self.folder is None:
            return None
        result = self.pico.private(self._owned() + r'''
mkdir "$trial/.wine-session"
if test -n "$(pidof wineserver || true)"; then
''' + _WINE_SETUP + _SERVER + r'''
    server_matches
    wine_env "$proton/bin/wineserver" -k
    wine_env /system/bin/timeout 25 "$proton/bin/wineserver" -w
fi
''' + aot.IDLE + r'''
rm -f "$trial/.server"
rmdir "$trial/.wine-session"
''', check=False)
        return result.returncode == 0

    def cleanup(self):
        if self.folder is None:
            return None
        result = self.pico.private(self._owned() + r'''
mkdir "$trial/.wine-session"
test ! -e "$trial/.server"
''' + aot.IDLE + r'''
rm -rf "$trial"
test ! -e "$trial"
''', check=False)
        return result.returncode == 0


class _FixedThermalSample:
    def __init__(self, sample):
        self.sample = sample

    def thermal(self):
        return self.sample


def run(pico, pair_dir, output_dir, *, wide=False, large=False, partial=False, measure_timing=False):
    if sum((wide, large, partial)) > 1:
        raise ValueError("Choose one FOC fixture size")
    if measure_timing and not (wide or large):
        raise ValueError("Device timing requires the wide probe or large probe")
    if __package__:
        from .foc_probe import read_inputs, run_series
    else:
        from foc_probe import read_inputs, run_series

    fixture = {"partial": True} if partial else {"large": True} if large else {"wide": True} if wide else {}
    payloads, version = read_inputs(pair_dir, **fixture)
    if partial and b"STRATOS_FEX_REPLAY_MAIN" not in payloads["libarm64ecfex.dll"]:
        raise ValueError("Partial replay requires a main-only FEX pair")
    clock = _clock_payload() if measure_timing else None
    output_dir.mkdir(parents=True, mode=0o700)
    transport = DeviceTransport(pico, partial=partial)
    status = {"trial": None, "registry_before": None, "registry_after": None,
              "wine_stopped": None, "cleanup": None, "failure": None}
    boot_output = None
    try:
        pico.verify()
        transport.sample("preflight")
        status["registry_before"] = transport.registry_digests()
        transport.stage(payloads, clock)
        boot_status, boot_output = transport.boot()
        if boot_status:
            raise ValueError(f"Private Wine initialization exited {boot_status}")
        if partial:
            if __package__:
                from .foc_partial import run_partial
            else:
                from foc_partial import run_partial
            report = run_partial(transport, payloads["original"], version, output_dir)
        else:
            report = run_series(transport, payloads, version, output_dir)
        report_file = output_dir / "report.json"
        report_file.write_text(json.dumps(report, indent=2) + "\n")
        if measure_timing:
            if __package__:
                from .foc_timing import measure
            else:
                from foc_timing import measure
            report["timing"] = measure(transport, report, output_dir)
            updated_report = report_file.with_suffix(".json.tmp")
            updated_report.write_text(json.dumps(report, indent=2) + "\n")
            updated_report.replace(report_file)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        status["failure"] = str(error)
    finally:
        status["trial"] = transport.folder
        if measure_timing:
            status["timing_cpu"] = transport.timing_cpu
            status["timing_clock_sha256"] = hashlib.sha256(clock).hexdigest()
        try:
            status["wine_stopped"] = transport.stop()
            if status["wine_stopped"] is False:
                status["failure"] = (status["failure"] or "") + " Could not verify the private Wine server stopped."
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            status["failure"] = (status["failure"] or "") + f" Wine shutdown failed: {error}"
        try:
            if status["registry_before"] is not None:
                status["registry_after"] = transport.registry_digests()
                if status["registry_after"] != status["registry_before"]:
                    status["failure"] = (status["failure"] or "") + " Original registry digest changed."
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            status["failure"] = (status["failure"] or "") + f" Registry verification failed: {error}"
        try:
            status["cleanup"] = transport.cleanup() if status["wine_stopped"] is True else None
            if status["cleanup"] is False:
                status["failure"] = (status["failure"] or "") + " Could not verify safe removal of the trial directory."
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            status["failure"] = (status["failure"] or "") + f" Device cleanup failed: {error}"
        if boot_output is not None:
            (output_dir / "wineboot.log").write_bytes(boot_output)
        if transport.failure_output:
            (output_dir / "transport-failure.log").write_bytes(transport.failure_output)
        (output_dir / "thermal.json").write_text(json.dumps(transport.thermal, indent=2) + "\n")
        (output_dir / "status.json").write_text(json.dumps(status, indent=2) + "\n")
    return status["failure"] is None and status["cleanup"] is True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pair_dir", type=Path)
    parser.add_argument("output_dir", type=Path)
    fixtures = parser.add_mutually_exclusive_group()
    fixtures.add_argument("--wide", action="store_true", help="use the separate multi-page correctness probe")
    fixtures.add_argument("--large", action="store_true", help="use the separate 4096-target correctness probe")
    fixtures.add_argument("--partial", action="store_true", help="check mixed FXCC and JIT coverage")
    parser.add_argument("--measure", action="store_true", help="measure the selected multi-page probe after correctness checks")
    args = parser.parse_args(argv)
    if args.measure and not (args.wide or args.large):
        parser.error("--measure requires --wide or --large")
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial:
        parser.error("Set ANDROID_SERIAL to the authorized headset")
    return 0 if run(aot.Pico(serial), args.pair_dir, args.output_dir, wide=args.wide,
                    large=args.large, partial=args.partial, measure_timing=args.measure) else 1


if __name__ == "__main__":
    raise SystemExit(main())
