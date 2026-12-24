"""Run the self-authored JIT-origin EXE and DLL in a disposable B3110 prefix."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

from . import fex_profile_device, run_foc_device
from .jit_origin import read_snapshot
from .jit_scope import read_scope
from .jit_scope_trial import PIN as SCOPE_PIN

_GUEST = r"C:\foc\StratosFexProfileProbe.exe"
_PINNED = {
    "libarm64ecfex.dll": "3d7fba8cd8d85e5ba8b52c9c4699e3a33714ad90d00032c046755a1afcddcd04",
    "focprobe.exe": "be733012ff7449c66dd0dde2d468678769f11eaa4cfb0f769a3ac6743004a035",
    "worker.dll": "a3b3d1071ba65839a2977aaac7e7dfc589e0f542f8cd43e99f85f7d490e770f3",
}
_ENV = {
    "FEX_TSOENABLED": "1", "FEX_VECTORTSOENABLED": "1", "FEX_MEMCPYSETTSOENABLED": "1",
    "FEX_HALFBARRIERTSOENABLED": "0", "FEX_DISKCACHE": "0", "FEX_ENABLECODECACHINGWIP": "0",
    "STRATOS_FEX_JIT_ORIGIN": "1", "STRATOS_FEX_PROFILE_STATS": "1", "STRATOS_FEX_EXEC_PAGES": "1",
}


class ProbeTransport(run_foc_device.DeviceTransport):
    def __init__(self, pico, *, scope=False):
        super().__init__(pico)
        self.scope = scope
        self.scope_capture = None

    def sample(self, phase):
        sample = self.pico.thermal()
        self.thermal["thermal"].append({"phase": phase, "sample": sample})
        if sample.get("wakefulness") != "Awake":
            raise ValueError(f"Headset must be awake during {phase}")
        if sample.get("status") in {"4", "5", "6"}:
            raise ValueError(f"Android reported critical or higher thermal status during {phase}")

    def _allowed_environment(self, args, env, timed):
        if not timed and args == [_GUEST]:
            extra = {"STRATOS_FEX_JIT_SCOPE": {"1"}, "STRATOS_FEX_JIT_SCOPE_SAMPLE": {"1"}} if self.scope else {}
            return {**{key: {value} for key, value in _ENV.items()}, **extra, "STRATOS_ORIGIN_DLL": {"0", "1"}}
        return super()._allowed_environment(args, env, timed)

    def stage(self, payloads):
        self._create_prefix()
        self.pico.private(self._owned() + '''
test ! -e "$trial/.wine-session"
mkdir "$trial/prefix/drive_c/stratos-xr"
''')
        self._put("windows/system32/libarm64ecfex.dll", payloads["libarm64ecfex.dll"])
        self._put("foc/StratosFexProfileProbe.exe", payloads["focprobe.exe"])
        self._put("foc/worker.dll", payloads["worker.dll"])

    def run_probe(self, mode):
        label = {"0": "exe", "1": "dll"}[mode]
        extra = {"STRATOS_FEX_JIT_SCOPE": "1", "STRATOS_FEX_JIT_SCOPE_SAMPLE": "1"} if self.scope else {}
        status, output, _ = self._invoke([_GUEST], {**_ENV, **extra, "STRATOS_ORIGIN_DLL": mode}, label)
        if status != 0 or output.count(b"JIT-ORIGIN PROBE OK") != 1:
            raise ValueError("Self-authored guest failed")
        return output

    def collect(self):
        extra = " window-jit-scope-v1.bin:4096" if self.scope else ""
        result = self.pico.private(self._owned() + '''
test ! -e "$trial/.wine-session"
cd "$trial/prefix/drive_c/stratos-xr"
for stamp in window-jit-origin-v1.bin:4096 window-profile-stats-v1.bin:65536''' + extra + '''; do
    file=${stamp%:*}
    test -f "$file" && test ! -L "$file" || exit 1
    test "$(wc -c < "$file")" -eq "${stamp#*:}"
    cat "$file"
done
''')
        raw = result.stdout
        if self.scope and len(raw) == 2 * 4096 + 65536:
            raw, self.scope_capture = raw[:-4096], raw[-4096:]
        if len(raw) != 4096 + 65536:
            raise ValueError("Incomplete private JIT origin and legacy archive")
        origin = read_snapshot(raw[:4096])
        legacy = fex_profile_device.decode(raw[4096:], origin["wine_pid"], "oryon-10x")
        if (origin["state"] != "final" or legacy["counter_hz"] != origin["frequency_hz"]
                or not origin["main_candidate_units_upper_bound"] or not origin["origins"]["other_image"]["units"]):
            raise ValueError("Private guest origins or counter clocks did not verify")
        if self.scope:
            scope = read_scope(self.scope_capture or b"", expected_pid=origin["wine_pid"])
            if (scope["state"] != "final" or scope["sample_period"] != 1 or not scope["results"]["compiled"]
                    or scope["frequency_hz"] != origin["frequency_hz"]
                    or scope["attempts"] != legacy["totals"]["jit_attempt"]):
                raise ValueError("Private scope and legacy attempt counts disagree")
        return raw, origin


def run(pico, payloads, output, mode, *, scope=False):
    output.mkdir(mode=0o700)
    transport = ProbeTransport(pico, scope=scope)
    status = {}
    try:
        pico.verify()
        transport.sample("preflight")
        status["registry_before"] = transport.registry_digests()
        transport.stage(payloads)
        code, log = transport.boot()
        (output / "wineboot.log").write_bytes(log)
        if code != 0:
            raise ValueError("Private Wine boot failed")
        (output / "probe.log").write_bytes(transport.run_probe(mode))
        raw, decoded = transport.collect()
        (output / "origin.bin").write_bytes(raw[:4096])
        (output / "profile.bin").write_bytes(raw[4096:])
        if transport.scope_capture is not None:
            (output / "scope.bin").write_bytes(transport.scope_capture)
        (output / "origin.json").write_text(json.dumps(decoded, indent=2) + "\n")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        status["failure"] = str(exc)
    finally:
        status["trial"] = transport.folder
        if transport.failure_output:
            (output / "transport-failure.log").write_bytes(transport.failure_output)
        try:
            status["wine_stopped"] = transport.stop()
            status["cleanup"] = transport.cleanup() if status["wine_stopped"] else None
            if status.get("registry_before") is not None:
                status["registry_after"] = transport.registry_digests()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            status["cleanup_failure"] = str(exc)
        (output / "status.json").write_text(json.dumps(status, indent=2) + "\n")
        (output / "thermal.json").write_text(json.dumps(transport.thermal, indent=2) + "\n")
    return (not status.get("failure") and not status.get("cleanup_failure")
            and status.get("cleanup") is True and status.get("registry_before") == status.get("registry_after"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path, help="pinned jit-origin ARM64EC libarm64ecfex.dll")
    parser.add_argument("guest", type=Path, help="folder with the pinned self-authored focprobe.exe and worker.dll")
    parser.add_argument("output", type=Path, help="fresh output directory")
    parser.add_argument("--exe-only", action="store_true", help="use the guest main program's computation")
    parser.add_argument("--scope", action="store_true", help="verify the independent JIT-scope candidate")
    args = parser.parse_args(argv)
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial:
        parser.error("Set ANDROID_SERIAL to the separately verified B3110")
    try:
        payloads = {name: (args.candidate if name == "libarm64ecfex.dll" else args.guest / name).read_bytes()
                    for name in _PINNED}
        pins = {**_PINNED, "libarm64ecfex.dll": SCOPE_PIN} if args.scope else _PINNED
        if any(hashlib.sha256(data).hexdigest() != pins[name] for name, data in payloads.items()):
            raise ValueError("Expected the host-verified candidate and only the self-authored PE pair")
        return 0 if run(run_foc_device.aot.Pico(serial), payloads, args.output, "0" if args.exe_only else "1", scope=args.scope) else 1
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
