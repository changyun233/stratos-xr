#!/usr/bin/env python3
"""Exercise x86-64 thread creation and normal exits in the isolated 2D Wine profile."""
import argparse
import json
import re
import shlex
import struct
import subprocess
import time

if __package__:
    from . import window_1080 as window, window_fex as fex
else:
    import window_1080 as window, window_fex as fex


NAME = "StratosFexCollectProbe"
PROFILE = "StratosFexProfileProbe"
EXE_SHA = "6d55cf363008336b788e7467083592edef9d41306c0e1392c8fce089a1d7de4a"
REPORT = struct.Struct("<8I2Q48I")
FILE_NAME = re.compile(r"worker-test-[0-9a-f]{16}\.bin")
STATS_NAME = re.compile(r"window-fex-collect-([1-9][0-9]{0,9})-[1-9][0-9]{0,18}\.bin")
STATS = struct.Struct("<8sII6Q")


def reference():
    words = []
    mask = (1 << 32) - 1
    for slot in range(48):
        value = 0x79B13642 + slot
        for i in range(16384):
            value ^= (value << 13) & mask
            value ^= value >> 17
            value ^= (value << 5) & mask
            value = (value + (i ^ (slot * 31))) & mask
        words.append(value)
    return words


def verify(data, enabled):
    if len(data) != REPORT.size:
        raise ValueError("Missing or incomplete thread report")
    magic, version, mode, pid, waves, lanes, steps, error, freq, ticks, *words = REPORT.unpack(data)
    if ((magic, version, mode) != (0x58454653, 1, int(enabled)) or not pid or not freq or
            (waves, lanes, steps, error) != (12, 4, 16384, 0) or not ticks or words != reference()):
        raise ValueError("Unexpected thread test result")
    return dict(wine_pid=pid, enabled=enabled, verified_workers=len(words), elapsed_ms=1000 * ticks / freq)


def decode_counters(data, enabled):
    if len(data) != 4096 or any(data[STATS.size:]):
        raise ValueError("Unexpected counter page layout")
    magic, version, mode, exits, calls, blocks, attempted, released, failed = STATS.unpack_from(data)
    if ((magic, version, mode) != (b"FXEXIT01", 1, 2 if enabled else 1)
            or not exits >= calls or not blocks >= calls or bool(blocks) != bool(calls)
            or released + failed > attempted or (attempted and not blocks)
            or (not enabled and calls)):
        raise ValueError("Inconsistent FEX exit counters")
    return dict(eligible_exits=exits, nonempty=calls, blocks=blocks,
                attempted_bytes=attempted, decommitted_bytes=released, failed_bytes=failed)


def shortcut(enabled, *, profile=False):
    env = {"WINEDEBUG": "-all", "FEX_TSOENABLED": "1", "FEX_MULTIBLOCK": "1", "FEX_MAXINST": "500",
           "FEX_DISKCACHE": "0", "FEX_RPMALLOC_EXIT_COLLECT": str(int(enabled))}
    if profile:
        if enabled:
            raise ValueError("Keep profile and collection modes separate")
        env[fex.PROFILE_ENV.decode()] = "1"
    entry = window.probe_shortcut(4, True, host=(PROFILE if profile else NAME) + ".exe", extra_env=env)
    entry = entry.replace(b"screenSize=1280x720", b"screenSize=1920x1080")
    if not {b"screenSize=1920x1080", b"stratosWindow=1", b"mapMergeShim=1"}.issubset(entry.splitlines()):
        raise ValueError("Unexpected application profile")
    return entry


def read_only(script):
    command = f"""set -eu
test -f {window.HOME}/.stratos-ui-test
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test ! -L {window.BASE}
cd {window.BASE}
{script}"""
    return subprocess.check_output(["adb", "shell", "-T", shlex.join(
        ["run-as", window.APP, "sh", "-ec", command])], timeout=15)


def names():
    raw = read_only('for f in worker-test-*.bin window-fex-collect-*.bin; do '
                    'if test -f "$f" && test ! -L "$f"; then echo "$f"; fi; done')
    return {n for n in raw.decode("ascii").splitlines() if FILE_NAME.fullmatch(n) or STATS_NAME.fullmatch(n)}


def run(mode):
    if mode not in ("lifetime", "core-lto", "profile-stats", "profile-causes", "control", "exit"):
        raise ValueError("Unknown mode")
    enabled = mode == "exit"
    binary = (window.ROOT / "build/fex-collect-probe" / (NAME + ".exe")).read_bytes()
    if window.sha(binary) != EXE_SHA:
        raise ValueError("Unexpected probe executable")
    private_path = window.private(window.LOCAL_PREFIX + "pwd").decode().strip()
    collecting = mode in ("control", "exit")
    window.check_build("collect" if collecting else mode)
    profile = mode in ("profile-stats", "profile-causes")
    if profile:
        fex.require_new_profile()
    name = PROFILE if profile else NAME
    label = name + ("On" if enabled else "Off")
    desktop = window.DESKTOP + label + ".desktop"
    window.stage(window.BASE + "/" + name + ".exe", binary)
    window.stage(desktop, shortcut(enabled, profile=profile))
    before = names()
    window.start_shortcut(private_path + "/" + desktop, label)
    until = time.monotonic() + 60
    while time.monotonic() < until:
        time.sleep(1)
        files = names() - before
        new = {n for n in files if FILE_NAME.fullmatch(n)}
        if len(new) > 1:
            raise ValueError("Ambiguous thread test output")
        if new:
            name = new.pop()
            data = read_only(f'test ! -L {name}; test "$(stat -c %s {name})" = {REPORT.size}; cat {name}')
            result = dict(mode=mode, file=name, **verify(data, enabled))
            if profile:
                if __package__:
                    from .fex_profile_device import snapshot
                else:
                    from fex_profile_device import snapshot
                _, counts = snapshot(["adb"], result["wine_pid"], mode)
                if (counts["retired"] < result["verified_workers"] or counts["dropped"]
                        or not counts["totals"]["jit_ticks"] or not counts["totals"]["jit_attempt"]):
                    raise ValueError("Profile lacks JIT or worker lifecycle counters")
                result.update({key: counts[key] for key in ("counter_hz", "retired", "started", "live", "totals")})
                if mode == "profile-causes":
                    counters = counts["causes"]
                    if not all(counters[key] for key in ("ir_success", "guest_instructions", "code_bytes", "lookup")):
                        raise ValueError("Probe did not exercise extended compilation counters")
                    result.update(causes=counters)
            if collecting:
                pages = [n for n in files if STATS_NAME.fullmatch(n)
                         and int(STATS_NAME.fullmatch(n)[1]) == result["wine_pid"]]
                if len(pages) != 1:
                    raise ValueError("Missing or ambiguous FEX counter page")
                page = pages[0]
                data = read_only(f'test ! -L {page}; test "$(stat -c %s {page})" = 4096; cat {page}')
                stats = decode_counters(data, enabled)
                if stats["eligible_exits"] < result["verified_workers"] or stats["failed_bytes"]:
                    raise ValueError("Worker exits unobserved or a decommit failed")
                result.update(counters=stats, page=page)
            return result
    raise TimeoutError("The probe did not complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("lifetime", "core-lto", "profile-stats", "profile-causes", "control", "exit"))
    print(json.dumps(run(parser.parse_args().mode)))
