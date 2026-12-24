"""Compare archived JIT-origin snapshots from one isolated game launch."""

import argparse
import hashlib
import json
from pathlib import Path
import re

from .fex_profile_device import decode as decode_legacy
from .jit_origin import read_snapshot
from .pico_boot import UPTIME_STEP_NS

_PHASES = ("first", "vfs3", "vfs4", "start", "menu", "final")
_IDENTITY = ("pid", "start_ticks", "ticks_per_second", "build_id", "clock",
             "process_created", "wine_pid", "fex_sha256")
_GUARDS = ("guarded_execution", "guarded_watch", "single_step", "other_excluded")
_CANDIDATE = {
    "units": "main_candidate_units_upper_bound",
    "host_bytes": "main_candidate_host_bytes_upper_bound",
    "compile_ticks": "main_candidate_compile_ticks_upper_bound",
}


def _integer(value, *, minimum=0):
    if type(value) is not int or not minimum <= value < 1 << 64:
        raise ValueError("Invalid stage identity or clock integer")
    return value


def _bounds(record):
    earliest = _integer(record["earliest_ns"])
    latest = _integer(record["latest_ns"])
    if latest < earliest:
        raise ValueError("Inverted stage clock bracket")
    return earliest, latest


def _uptime_bounds(record):
    earliest, latest = _bounds(record)
    if earliest % UPTIME_STEP_NS or latest - earliest != UPTIME_STEP_NS - 1:
        raise ValueError("Stage clock bracket is not an Android uptime reading")
    return earliest, latest


def _snapshot(path):
    metadata = json.loads(path.with_suffix(".json").read_text())
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != metadata["sha256"]:
        raise ValueError("Snapshot SHA-256 mismatch")
    return raw, metadata


def _identity(metadata):
    identity = {key: metadata[key] for key in _IDENTITY}
    for key in ("pid", "wine_pid", "ticks_per_second"):
        _integer(identity[key], minimum=1)
    ticks = _integer(identity["start_ticks"])
    hz = identity["ticks_per_second"]
    if (identity["clock"] != "CLOCK_BOOTTIME" or 10**9 % hz
            or not re.fullmatch(r"[1-9][0-9]{0,19}", identity["build_id"])
            or not re.fullmatch(r"[0-9a-f]{64}", identity["fex_sha256"])):
        raise ValueError("Invalid stage clock, game build, or FEX identity")
    period = 10**9 // hz
    created, latest = _bounds(identity["process_created"])
    if created != ticks * period or latest >= created + period:
        raise ValueError("Process creation bracket disagrees with start ticks")
    return identity


def _share(numerator, denominator):
    return numerator / denominator if denominator else None


def _delta(current, previous):
    output = {}
    for name, row in current["origins"].items():
        old = previous["origins"][name] if previous else dict.fromkeys(row, 0)
        delta = {field: value - old[field] for field, value in row.items()}
        if min(delta.values()) < 0:
            raise ValueError("Cumulative JIT origin counters decreased")
        guards = {key: delta[key] for key in _GUARDS}
        guarded = sum(guards.values())
        if (guarded > delta["units"] or delta["host_bytes"] < delta["units"]
                or delta["unguarded_host_bytes"] > delta["host_bytes"]
                or delta["unguarded_compile_ticks"] > delta["compile_ticks"]):
            raise ValueError("Inconsistent stage counter deltas")
        output[name] = {key: delta[key] for key in _CANDIDATE} | {"excluded_units": guards}
    candidate = {key: current[field] - (previous[field] if previous else 0)
                 for key, field in _CANDIDATE.items()}
    if min(candidate.values()) < 0 or (not candidate["units"] and any(candidate.values())):
        raise ValueError("Inconsistent stage candidate deltas")
    output["total"] = {key: sum(row[key] for row in output.values()) for key in _CANDIDATE}
    candidate["unit_share_of_origin_completed"] = _share(candidate["units"], output["total"]["units"])
    candidate["compile_share_of_origin_ticks"] = _share(candidate["compile_ticks"], output["total"]["compile_ticks"])
    output["main_candidate_upper_bound"] = candidate
    for row in output.values():
        row["compile_seconds"] = row["compile_ticks"] / current["frequency_hz"]
    return output


def compare_final(origin: dict, legacy_raw: bytes) -> dict:
    """Place finalized origin counters beside the same process's older scopes."""
    if origin["state"] != "final":
        raise ValueError("Legacy comparison requires finalized origin counters")
    legacy = decode_legacy(legacy_raw, origin["wine_pid"], "oryon-10x")
    frequency = origin["frequency_hz"]
    if legacy["counter_hz"] != frequency:
        raise ValueError("Legacy profile uses a different timer frequency")
    attempts = legacy["totals"]["jit_attempt"]
    legacy_ticks = legacy["totals"]["jit_ticks"]
    total = origin["total"]
    candidate = {key: origin[field] for key, field in _CANDIDATE.items()}
    return {
        "wine_pid": origin["wine_pid"],
        "frequency_hz": frequency,
        "legacy": {
            "compile_attempts": attempts,
            "compile_block_seconds": legacy_ticks / frequency,
            "dropped_thread_slots": legacy["dropped"],
            "live_thread_slots_at_archive": legacy["live"],
        },
        "origin_total": {
            "completed_units": total["units"],
            "compile_code_seconds": total["compile_ticks"] / frequency,
        },
        "main_candidate_upper_bound": {
            **candidate,
            "compile_code_seconds": candidate["compile_ticks"] / frequency,
            "unit_share_of_origin_completed": _share(candidate["units"], total["units"]),
            "compile_share_of_origin_ticks": _share(candidate["compile_ticks"], total["compile_ticks"]),
            # Legacy slots that were dropped can omit work. Avoid a partial denominator.
            "units_per_legacy_attempt": candidate["units"] / attempts if attempts and not legacy["dropped"] else None,
            "compile_code_share_of_legacy_compile_block": (
                candidate["compile_ticks"] / legacy_ticks if legacy_ticks and not legacy["dropped"] else None
            ),
        },
    }


def _legacy_comparison(directory, metadata, decoded):
    path = directory / "final.profile.bin"
    if not path.exists() and not path.with_suffix(".json").exists():
        return None
    raw, profile = _snapshot(path)
    if (profile["wine_pid"] != decoded["wine_pid"] or profile["layout"] != "oryon-10x"
            or profile["source"] != "jit-origin" or profile.get("origin_sha256") != metadata["sha256"]):
        raise ValueError("Legacy profile is not paired with the final origin snapshot")
    return compare_final(decoded, raw)


def analyze(directory: Path) -> dict:
    """Read fixed stage names. Missing milestones leave longer intervals."""
    identity = previous = preceding = previous_after = previous_hash = None
    prior_phase = "process_created"
    stages = []
    final_status = "absent"
    legacy_comparison = None
    for phase in _PHASES:
        path = directory / f"{phase}.bin"
        if not path.exists() and not path.with_suffix(".json").exists():
            continue
        raw, metadata = _snapshot(path)
        final = phase == "final"
        if final:
            if metadata.get("finalized") is not True:
                final_status = "unfinalized_excluded"
                continue
            decoded = read_snapshot(raw, expected_pid=_integer(metadata["wine_pid"], minimum=1))
            if decoded["state"] != "final":
                raise ValueError("Final sidecar and payload states disagree")
            if (metadata.get("shutdown_complete") is not True or metadata.get("normal_exit") is not True
                    or type(metadata.get("game_exit_code")) is not int or metadata["game_exit_code"] != 0):
                final_status = "exit_unverified_excluded"
                continue
            if not all(key in metadata for key in (*_IDENTITY, "before", "after")):
                final_status = "unbound_excluded"
                continue
        else:
            if metadata.get("finalized") is not False or metadata.get("stable_reads") != 2:
                raise ValueError("Live sidecar lacks matching idle-read attestation")
            # The capture wrapper attests that it compared physically separate reads.
            decoded = read_snapshot(raw, expected_pid=_integer(metadata["wine_pid"], minimum=1),
                                    confirmation=raw)
            if decoded["state"] != "live":
                raise ValueError("Live sidecar and payload states disagree")
        seen = _identity(metadata)
        before, before_last = _uptime_bounds(metadata["before"])
        after_first, after = _uptime_bounds(metadata["after"])
        if before_last >= after_first or before < _bounds(seen["process_created"])[1]:
            raise ValueError("Stage reads have an invalid clock bracket")
        if identity is None:
            if phase != "first":
                raise ValueError("First stable live snapshot is required")
            identity = seen
            preceding = _bounds(identity["process_created"])
        elif identity != seen or previous["frequency_hz"] != decoded["frequency_hz"]:
            raise ValueError("Stage identity or counter frequency changed")
        terminal_boundary = None
        if final:
            if metadata.get("last_live_sha256") != previous_hash:
                raise ValueError("Final snapshot SHA-256 binding to the last live stage disagrees")
            if metadata.get("exit_mark") is True and before >= preceding[1]:
                terminal_boundary = "pre_close_marker"
            elif metadata.get("exit_mark") is not True and (before, before_last) == previous_after:
                terminal_boundary = "last_live_after"
            else:
                raise ValueError("Final bracket has no validated pre-close or last live boundary")
        if not final and before < preceding[1]:
            raise ValueError("Stage clock brackets overlap or run backwards")
        stages.append({
            "from": prior_phase,
            "to": phase,
            "snapshot_bracket_ns": {"earliest_ns": before, "latest_ns": after},
            "elapsed_bounds_ns": {"min_ns": max(0, before - preceding[1]), "max_ns": after - preceding[0]},
            "counts": _delta(decoded, previous),
        })
        previous, preceding, prior_phase = decoded, (before, after), phase
        previous_after = after_first, after
        previous_hash = metadata["sha256"]
        if final:
            stages[-1]["terminal_boundary"] = terminal_boundary
            final_status = "included"
            legacy_comparison = _legacy_comparison(directory, metadata, decoded)
    if not stages:
        raise ValueError("No first stable live snapshot")
    return {
        "identity": identity,
        "frequency_hz": previous["frequency_hz"],
        "stages": stages,
        "missing_live_stages": [phase for phase in _PHASES[:-1] if phase not in {s["to"] for s in stages}],
        "final_status": final_status,
        "legacy_comparison": legacy_comparison,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(analyze(args.directory), indent=2))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Stage record rejected: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
