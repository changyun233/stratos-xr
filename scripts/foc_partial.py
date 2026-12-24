"""Check that a partial FXCC and fresh JIT coexist in the same self-test PE."""

import hashlib
import re

if __package__:
    from . import foc_probe as probe
    from .foc_cache import inspect_cache
else:
    import foc_probe as probe
    from foc_cache import inspect_cache

HALF = {"STRATOS_FOC_HALF": "1"}
HALF_RESULT = "9ce169e614194662"
FULL_RESULT = "fdb9a64370ceffdf"


def run_partial(transport, guest, version, output):
    report = {"version": version, "sample": "partial", "stages": {},
              "probe_sha256": hashlib.sha256(guest).hexdigest()}
    cache_entries = None
    transport.put_probe(guest)

    def run(label, args, settings):
        status, raw = transport.run(args, probe._ENV | settings)
        with (output / f"{label}.log").open("xb") as stream:
            stream.write(raw)
        if status:
            raise ValueError(f"{label}: unexpected exit {status}")
        return raw.decode("utf-8", "replace").replace("\r", "")

    def stage(label, settings, *, half=False, cached=False, mixed=False):
        text = run(label, [probe._PROBE], settings | (HALF if half else {}))
        info = probe._check_guest(
            text, label, "offline" if cached else "jit",
            offline=bool(settings), variant=0, cache_entries=cache_entries,
            wide=True, main=bool(settings.get(probe._MAIN_FLAG)),
            expected_result=HALF_RESULT if half else FULL_RESULT, allow_mixed=mixed,
        )
        report["stages"][label] = info
        return info

    full = stage("full-jit", {})
    captured = stage("capture-half", probe._OFFLINE, half=True)
    half_rvas = set(captured["jit_rvas"])
    uncached = set(full["jit_rvas"]) - half_rvas
    if len(uncached) != 128 or not half_rvas < set(full["jit_rvas"]):
        raise ValueError("The half and full JIT runs did not produce distinct entry coverage")

    codemap = transport.codemap_snapshot()
    if not codemap:
        raise ValueError("Partial capture did not leave a CodeMap")
    # Generation consumes pending map entries. Restore the captured map as
    # a nonempty sentinel so replay must preserve existing data, too.
    module, config = captured["module"], captured["config"]
    filename = f"{module}-{config}"
    transport.backup_pending_codemap()
    try:
        generation = run("generate", [probe._FOC, "process-all", "--main-only", "focprobe.exe"], probe._OFFLINE)
    finally:
        transport.restore_pending_codemap()
    generated = int(probe._one(r"Successfully populated cache .*[/\\]" + re.escape(filename)
                              + r" \((\d+) blocks\) via " + re.escape(module) + "$",
                              generation, "generate"))
    cache = transport.read_cache(filename)
    metadata = inspect_cache(cache, version)
    cache_entries = metadata["entries"]
    if generated != len(half_rvas) or cache_entries < generated:
        raise ValueError("FXCC generation did not match captured half coverage")
    report["cache"] = {**metadata, "filename": filename, "blocks": generated,
                       "sha256": hashlib.sha256(cache).hexdigest()}

    if transport.codemap_snapshot() != codemap:
        raise ValueError("Generation altered the CodeMap beyond the pending entries")
    for label, half, mixed in (("main-half", True, False), ("main-full", False, True)):
        info = stage(label, probe._MAIN, half=half, cached=True, mixed=mixed)
        if (info["module"], info["config"]) != (module, config):
            raise ValueError(f"{label}: PE or compiler configuration changed")
        if mixed and (info["jit"] != len(uncached) or set(info["jit_rvas"]) != uncached):
            raise ValueError(f"{label}: fallback JIT did not match the uncovered full-run entries")
        if transport.codemap_snapshot() != codemap or transport.read_cache(filename) != cache:
            raise ValueError(f"{label}: read-only replay changed the CodeMap or FXCC")
        info.update(codemap_unchanged=True, cache_unchanged=True)
    report["codemap_snapshot_sha256"] = hashlib.sha256(codemap).hexdigest()
    return report
