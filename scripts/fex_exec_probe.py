#!/usr/bin/env python3
"""Run only the in-tree exception/branch fixture in an idle isolated prefix."""
import argparse
import importlib.util
import json
import time

if __package__:
    from . import fex_collect_probe as probe, fex_profile_device as profile, window_fex as fex
else:
    import fex_collect_probe as probe, fex_profile_device as profile, window_fex as fex

PROBES = fex.ROOT / "tools/probes/fex-exec-test"
spec = importlib.util.spec_from_file_location("exec_test_report", PROBES / "check.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)
DIGEST = "8de22bea56c5327bf7e321d587b99dc228a1603fa18d597bb1fa53cf336d22a0"
FOLDER = "exec-test-" + DIGEST[:16]
EXE = probe.PROFILE + ".exe"
OUTPUT = "exec-pages-test.bin"
MODES = ("profile-causes", *profile.EXEC_MODES)


def desktop(mode):
    if mode not in MODES:
        raise ValueError("Expected control or candidate")
    entry = probe.shortcut(False, profile=True)
    needle = EXE.encode() + b"\nStartupWMClass="
    if entry.count(needle) != 1 or fex.EXEC_ENV in entry:
        raise ValueError("Unexpected launcher shape")
    entry = entry.replace(needle, FOLDER.encode() + b"\\" * 4 + needle)
    if mode in profile.EXEC_MODES:
        flag = fex.PROFILE_ENV + b"=1"
        if entry.count(flag) != 1:
            raise ValueError("Missing counter flag")
        entry = entry.replace(flag, flag + b" " + fex.EXEC_ENV + b"=1")
    return entry


def assess(mode, data, counters):
    fields = report.verify(data)
    c = counters["causes"]
    full = c["other_flush"]
    total = sum(c["debug_" + kind] for kind in ("enter", "leave", "change"))
    if counters["dropped"] or not c["debug_change"] or not c["ir_success"]:
        raise ValueError("Missing private compilation data")
    if mode not in MODES or (c["debug_enter"], c["debug_leave"], c["debug_change"]) != (8, 8, 80):
        raise ValueError("Unexpected debug lifecycle")
    expected_partial = 64 if mode in profile.EXEC_MODES else 0
    decisions = counters.get("exec_pages", {})
    if (decisions.get("partial", 0) != expected_partial or total - full != expected_partial
            or bool(decisions) != bool(expected_partial) or sum(decisions.values()) != expected_partial
            or c["private_full"] or c["full_flush"]):
        raise ValueError(f"Unexpected full clears or branch outcomes: {full}, {decisions}")
    return dict(mode=mode, wine_pid=counters["pid"], sha256=fex.sha(data),
                calls=fields["calls"], hits=fields["hits"], sum=fields["sum"],
                resets=fields["flushes"], changes=total, full=full, causes=c,
                exec_pages=counters.get("exec_pages"))


def run(mode):
    entry = desktop(mode)
    binary = (PROBES / "out" / EXE).read_bytes()
    if fex.sha(binary) != DIGEST:
        raise ValueError("Build the pinned PE test first")
    fex.check_build(mode)
    fex.require_new_profile()
    path = fex.BASE + "/" + FOLDER
    output = fex.BASE + "/" + OUTPUT
    private = fex.private(probe.window.LOCAL_PREFIX + f"""
test ! -e {output} && test ! -L {output} || exit 1
test ! -L {fex.BASE} && test ! -L {path} || exit 1
mkdir -p {path}
pwd""").decode().strip()
    name = "StratosExec" + ("Control" if mode == MODES[0] else "Test") + DIGEST[:10]
    launcher = fex.DESKTOP + name + ".desktop"
    fex.stage(path + "/" + EXE, binary)
    fex.stage(launcher, entry)
    probe.window.start_shortcut(private + "/" + launcher, name)
    until = time.monotonic() + 60
    while time.monotonic() < until:
        time.sleep(1)
        data = probe.read_only(f"""if test -f {OUTPUT} && test ! -L {OUTPUT}; then
head -c {report.FORMAT.size + 1} {OUTPUT}
fi""")
        if len(data) >= report.FORMAT.size:
            _, counters = profile.snapshot(["adb"], None, mode)
            print("Wine PID", counters["pid"], "fixture digest", fex.sha(data), flush=True)
            return assess(mode, data, counters)
    raise TimeoutError("No complete test report")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODES)
    print(json.dumps(run(parser.parse_args().mode)))
