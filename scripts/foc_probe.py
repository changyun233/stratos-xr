"""Shared, deterministic FEX offline compilation checks for the in-tree guest only."""

import hashlib
from pathlib import Path
import re
import struct

if __package__:
    from .foc_cache import inspect_cache
else:
    from foc_cache import inspect_cache

_FIXTURES = Path(__file__).resolve().parents[1] / "build/foc-probe"
_DLL, _COMPILER = "libarm64ecfex.dll", "FEXOfflineCompiler64.exe"
_FOC, _PROBE = "C:\\foc\\" + _COMPILER, r"C:\foc\focprobe.exe"
_ENV = {
    "FEX_TSOENABLED": "1", "FEX_VECTORTSOENABLED": "1", "FEX_MEMCPYSETTSOENABLED": "1",
    "FEX_HALFBARRIERTSOENABLED": "0", "FEX_SILENTLOG": "0", "FEX_DISKCACHE": "0",
    "FEX_MAXINST": "500", "FEX_MULTIBLOCK": "1", "FEX_ENABLECODECACHINGWIP": "0",
    "FEX_ENABLECODECACHEVALIDATION": "0", "STRATOS_FEX_AOT_PROBE": "1",
    "FEX_APP_CACHE_LOCATION": "C:\\foc\\data\\", "FEX_APP_CONFIG_LOCATION": "C:\\foc\\cfg\\",
    "FEX_APP_DATA_LOCATION": "C:\\foc\\data\\",
}
_OFFLINE = {"FEX_ENABLECODECACHINGWIP": "1"}
_DISK = {"FEX_DISKCACHE": "1"}
_MAIN_FLAG = "STRATOS_FEX_REPLAY_MAIN"
_MAIN = {**_OFFLINE, _MAIN_FLAG: "1"}
_MAIN_MARKER = "FEX main replay enabled"


def _pe_header(data: bytes, dll: bool) -> tuple[int, int]:
    if not (64 <= len(data) <= 16 * 1024 * 1024 and data.startswith(b"MZ")):
        raise ValueError("Invalid input PE file")
    offset, = struct.unpack_from("<I", data, 60)
    if not (64 <= offset <= len(data) - 88 and data[offset:offset + 6] == b"PE\0\0\x64\x86"):
        raise ValueError("Expected AMD64 PE header (also used by hybrid ARM64EC)")
    flags, magic = struct.unpack_from("<HH", data, offset + 22)
    if magic != 0x20B or bool(flags & 0x2000) != dll or not flags & 2:
        raise ValueError("Unexpected PE32+ file type")
    return struct.unpack_from("<I68xI", data, offset + 8)


def probe_identity(*, wide=False, large=False):
    if wide and large:
        raise ValueError("Choose one FOC fixture size")
    if large:
        return "FOCLARGE", "e273cbb185a828c1"
    if wide:
        return "FOCWIDE", "fdb9a64370ceffdf"
    return "FOCPROBE", "3724d3134dad75ff"


def read_inputs(pair_dir: Path, *, wide=False, large=False, partial=False) -> tuple[dict[str, bytes], str]:
    if partial and (wide or large):
        raise ValueError("Choose one FOC fixture size")
    label, _ = probe_identity(wide=wide or partial, large=large)
    build = pair_dir / "fexbuild"
    matches = re.findall(r"^OVERRIDE_HASH:STRING=([0-9a-f]{40})$",
                         (build / "CMakeCache.txt").read_text(), re.MULTILINE)
    if len(matches) != 1 or not any(bytes.fromhex(matches[0])):
        raise ValueError("Expected a single aot-foc build identity")
    version = matches[0]
    payloads = {}
    for name in (_DLL, _COMPILER):
        data = (build / "Bin" / name).read_bytes()
        timestamp, _ = _pe_header(data, name == _DLL)
        if timestamp or data[64:81] != b"Wine builtin DLL\0" or bytes.fromhex(version) not in data:
            raise ValueError(f"{name} does not match the deterministic Wine builtin pair")
        payloads[name] = data

    suffix = "-partial" if partial else "-large" if large else "-wide" if wide else ""
    fixtures = _FIXTURES.with_name(_FIXTURES.name + suffix)
    original, changed = [(fixtures / variant / "focprobe.exe").read_bytes()
                         for variant in ("original", "changed")]
    if (original == changed or len(original) != len(changed)
            or _pe_header(original, False) != _pe_header(changed, False)):
        raise ValueError("Guest variants must differ while retaining length, timestamp and SizeOfImage")
    marker = f"{label} base=".encode()
    if marker not in original or marker not in changed:
        raise ValueError("Unexpected self-test guest variant")
    payloads.update(original=original, changed=changed)
    return payloads, version


def _one(pattern, log, label):
    hits = re.findall(pattern, log, re.MULTILINE)
    if len(hits) != 1:
        raise ValueError(f"{label}: expected one {pattern!r}, found {len(hits)}")
    return hits[0]


def _check_guest(log, label, mode, *, offline, variant, cache_entries, wide=False, large=False, main=False,
                 expected_result=None, allow_mixed=False):
    name, result = probe_identity(wide=wide, large=large)
    base_text, actual_result = _one("^" + name + r" base=([0-9a-f]{16}) result=([0-9a-f]{16}) variant="
                                    + str(variant) + "$", log, label)
    if actual_result != (result if expected_result is None else expected_result):
        raise ValueError(f"{label}: unexpected guest result {actual_result}")
    base = int(base_text, 16)
    if base == 0 or log.count(name + " base=") != 1:
        raise ValueError(f"{label}: invalid probe output")
    if log.count(_MAIN_MARKER) != int(main) or (main and not offline):
        raise ValueError(f"{label}: unexpected main-only replay marker")
    config = module = None
    if offline:
        config, module, load_base = _one(
            r"FEX AOT probe: config=([0-9a-f]{16}) module=(focprobe\.exe-[0-9a-f]{16}) base=(0x[0-9a-f]+)$",
            log, label)
        if int(load_base, 16) != base:
            raise ValueError(f"{label}: guest and loader disagree about the image base")
    elif "FEX AOT probe: config=" in log:
        raise ValueError(f"{label}: offline cache unexpectedly enabled")
    jit = re.findall(r"FEX AOT probe: jit rip=(0x[0-9a-f]+)$", log, re.MULTILINE)
    disk = re.findall(r"FEX AOT probe: disk-installed rip=(0x[0-9a-f]+)$", log, re.MULTILINE)
    installed = 0
    if mode == "offline":
        count, install_base = _one(
            r"FEX AOT probe: installed=([0-9]+) base=(0x[0-9a-f]+) file=.*\\focprobe\.exe$", log, label)
        installed = int(count)
        if (not installed or installed != cache_entries or int(install_base, 16) != base
                or _one(r"Loaded cache: (focprobe\.exe-[0-9a-f]{16})$", log, label) != module):
            raise ValueError(f"{label}: offline cache installation mismatch")
    elif "Loaded cache: focprobe.exe-" in log or "FEX AOT probe: installed=" in log:
        raise ValueError(f"{label}: unexpected offline cache hit")
    if ((mode == "jit" and not jit) or (mode == "offline" and bool(jit) != allow_mixed)
            or (allow_mixed and mode != "offline") or (mode == "disk") != bool(disk)
            or log.count("FEX AOT probe:") != len(jit) + len(disk) + int(offline) + int(installed > 0)):
        raise ValueError(f"{label}: unexpected JIT, DiskCache or offline activity")
    if log.count("successfully validated cache") != int(label in {"validate", "main-validate"}):
        raise ValueError(f"{label}: wrong validation status")
    info = {"base": base, "module": module, "config": config, "variant": variant,
            "jit": len(jit), "disk_installed": len(disk), "offline_installed": installed,
            "rvas": sorted(int(rip, 16) - base for rip in jit + disk),
            "jit_rvas": sorted(int(rip, 16) - base for rip in jit)}
    if expected_result is not None:
        info["result"] = actual_result
    return info


def run_series(transport, payloads: dict[str, bytes], version: str, output_dir: Path) -> dict:
    """Use a fresh, private prefix. Each invocation is a separate Wine client."""
    wide = b"FOCWIDE base=" in payloads["original"]
    large = b"FOCLARGE base=" in payloads["original"]
    fixture = "large" if large else "wide" if wide else "standard"
    main_supported = (_MAIN_FLAG.encode() in payloads.get(_DLL, b""))
    report = {"version": version, "sample": fixture, "wide": wide, "large": large, "main_replay_supported": main_supported,
              "sha256": {k: hashlib.sha256(v).hexdigest()
                                            for k, v in payloads.items()}, "stages": {}}

    def run(label, args, changes, expected=0):
        with (output_dir / f"{label}.log").open("xb") as log:
            status, data = transport.run(args, {**_ENV, **changes})
            log.write(data)
        if status != expected:
            raise ValueError(f"{label}: expected exit {expected}, got {status}")
        text = data.decode("utf-8", "replace").replace("\r", "")
        if re.search(r"unhandled (?:page fault|exception)|failed to validate cache", text, re.I):
            raise ValueError(f"{label}: unhandled error in Wine log")
        report["stages"][label] = {"exit": status}
        return text

    def probe(label, mode, changes, variant=0):
        info = _check_guest(run(label, [_PROBE], changes), label, mode,
                            offline=changes.get("FEX_ENABLECODECACHINGWIP") == "1", variant=variant,
                            cache_entries=report.get("cache", {}).get("entries"), wide=wide, large=large,
                            main=changes.get(_MAIN_FLAG) == "1")
        report["stages"][label].update(info)
        return info

    transport.put_probe(payloads["original"])
    usage = run("usage", [_FOC], {}, 1)
    if "Usage: FEXOfflineCompiler64.exe" not in usage or "process-all --main-only" not in usage:
        raise ValueError("usage: incorrect offline compiler")
    baseline = probe("jit", "jit", {})
    cold = probe("disk-cold", "jit", {**_DISK, "STRATOS_FOC_PRIME": "1"} if wide or large else _DISK)
    warm = probe("disk-warm", "disk", _DISK)
    # A disk writer may publish only a subset before the cold process exits.
    # Keep every observed miss in the report, even if another run warms it.
    for attempt in (2, 3):
        if warm["rvas"] != baseline["rvas"] or not warm["jit"]:
            break
        warm = probe(f"disk-warm-{attempt}", "disk", _DISK)
    capture = probe("capture", "jit", _OFFLINE)
    if not (baseline["rvas"] == cold["rvas"] == warm["rvas"] == capture["rvas"]
            and len(set(capture["rvas"])) >= 2):
        raise ValueError("Expected multiple matching guest entry points across control runs")

    module, config = capture["module"], capture["config"]
    filename = f"{module}-{config}"
    generation = run("generate", [_FOC, "process-all", "--main-only", "focprobe.exe"], _OFFLINE)
    blocks = int(_one(r"Successfully populated cache .*[/\\]" + re.escape(filename)
                      + r" \((\d+) blocks\) via " + re.escape(module) + "$", generation, "generate"))
    if blocks != len(set(capture["rvas"])) or generation.count("Successfully populated cache") != 1:
        raise ValueError("generate: unexpected code map coverage")
    cache = transport.read_cache(filename)
    metadata = inspect_cache(cache, version)
    if metadata["entries"] < blocks or not metadata["relocations"]:
        raise ValueError("generate: incomplete FXCC data")
    if (wide or large) and (blocks < (4096 if large else 256)
                            or metadata["guest_pages"] < 2 or metadata["code_bytes"] <= 4096):
        raise ValueError(f"generate: {fixture} guest did not cover the expected entries and pages")
    report["cache"] = {**metadata, "filename": filename, "blocks": blocks,
                       "sha256": hashlib.sha256(cache).hexdigest()}

    def hit(label, **extra):
        info = probe(label, "offline", {**_OFFLINE, **extra})
        if (info["module"], info["config"]) != (module, config):
            raise ValueError(f"{label}: offline cache identity changed")

    hit("replay")
    hit("validate", FEX_ENABLECODECACHEVALIDATION="1")
    alternate = probe("config-miss", "jit", {**_OFFLINE, "FEX_MAXINST": "400"})
    if alternate["module"] != module or alternate["config"] == config:
        raise ValueError("config-miss: changed compiler option did not isolate the cache")
    transport.put_probe(payloads["changed"])
    try:
        changed = probe("image-miss", "jit", _OFFLINE, 1)
        if changed["module"] == module or changed["config"] != config:
            raise ValueError("image-miss: changed image did not isolate the cache")
        stale = run("stale", [_FOC, "generate", "--guest-x64-main",
                              "C:\\foc\\data\\codemap\\ready\\" + module], _OFFLINE, 1)
        if "Mapped PE does not match code map:" not in stale or "Successfully populated cache" in stale:
            raise ValueError("stale: compiler did not reject the mismatched PE")
    finally:
        transport.put_probe(payloads["original"])
    hit("restored")
    if main_supported:
        codemap = transport.codemap_snapshot()
        if not isinstance(codemap, bytes):
            raise ValueError("Expected binary code map snapshot")

        def main_probe(label, mode, reference, variant=0, **extra):
            info = probe(label, mode, {**_MAIN, **extra}, variant)
            if transport.codemap_snapshot() != codemap:
                raise ValueError(f"{label}: main-only replay changed the code map")
            keys = ("module", "config", "variant", "rvas", "jit", "offline_installed")
            if any(info[key] != reference[key] for key in keys):
                raise ValueError(f"{label}: main-only replay coverage or identity changed")
            report["stages"][label]["codemap_unchanged"] = True

        main_probe("main-replay", "offline", report["stages"]["replay"])
        main_probe("main-validate", "offline", report["stages"]["validate"], FEX_ENABLECODECACHEVALIDATION="1")
        main_probe("main-config-miss", "jit", alternate, FEX_MAXINST="400")
        transport.put_probe(payloads["changed"])
        try:
            main_probe("main-image-miss", "jit", changed, variant=1)
        finally:
            transport.put_probe(payloads["original"])
    if transport.read_cache(filename) != cache:
        raise ValueError("The original FXCC file changed during fallback checks")
    return report
