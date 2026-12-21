#!/usr/bin/env python3
"""Compare MSFS 2024 startup on Linux Steam Proton and PICO.

Each input JSON uses schema_version 1, platform (linux-steam-proton or pico),
build_id (Steam build number as a string), and cache_state (cold, warm, or
unknown). process_created and menu_ready contain earliest_ns and latest_ns
in the same local monotonic clock. Assert the first milestone only from the
game process and the second only when the full main-menu background is visible
and its controls respond. Use null when an event has not been verified.

manual_waits is a list of objects with start and end bounds in that clock.
Record only delays when startup was waiting solely for manual input. An empty
list records zero such waits. Use null if waiting time is unknown. The whole
elapsed duration is used for acceptance. Adjusted durations are reported too.
"""

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys


HOST = "linux-steam-proton"
PICO = "pico"
MAX_RATIO = 2


@dataclass(frozen=True)
class Bounds:
    earliest_ns: int
    latest_ns: int

    def since(self, earlier):
        return Bounds(max(0, self.earliest_ns - earlier.latest_ns), self.latest_ns - earlier.earliest_ns)


@dataclass(frozen=True)
class BootRun:
    build_id: str | None
    cache_state: str
    process_created: Bounds | None
    menu_ready: Bounds | None
    manual_wait: Bounds | None

    @property
    def elapsed(self):
        if self.process_created is None or self.menu_ready is None:
            return None
        return self.menu_ready.since(self.process_created)

    @property
    def elapsed_without_manual_wait(self):
        elapsed = self.elapsed
        if elapsed is None or self.manual_wait is None:
            return None
        return elapsed.since(self.manual_wait)


def read_bounds(value, label):
    if not isinstance(value, dict) or set(value) != {"earliest_ns", "latest_ns"}:
        raise ValueError(f"{label} must provide earliest_ns and latest_ns")
    first, last = value["earliest_ns"], value["latest_ns"]
    if type(first) is not int or type(last) is not int or not 0 <= first <= last < 2**64:
        raise ValueError(f"{label} must contain ordered unsigned 64-bit nanoseconds")
    return Bounds(first, last)


def read_waits(value, process, menu):
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError("manual_waits must be a list or null")
    shortest = longest = 0
    previous = process
    for i, wait in enumerate(value, 1):
        if not isinstance(wait, dict) or set(wait) != {"start", "end"}:
            raise ValueError(f"manual wait {i} must provide start and end")
        start = read_bounds(wait["start"], f"manual wait {i} start")
        end = read_bounds(wait["end"], f"manual wait {i} end")
        if start.earliest_ns > end.latest_ns:
            raise ValueError(f"manual wait {i} ends before it starts")
        if previous is not None and start.earliest_ns < previous.latest_ns:
            raise ValueError(f"manual wait {i} overlaps the previous wait or game creation")
        if menu is not None and end.latest_ns > menu.earliest_ns:
            raise ValueError(f"manual wait {i} overlaps the ready menu")
        duration = end.since(start)
        shortest += duration.earliest_ns
        longest += duration.latest_ns
        previous = end
    return Bounds(shortest, longest)


def read_run(data, platform):
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError(f"{platform}: expected a JSON object with schema_version 1")
    if data.get("platform") != platform:
        raise ValueError(f"expected {platform} input")
    build = data.get("build_id")
    if build is not None and (not isinstance(build, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", build)):
        raise ValueError(f"{platform}: build_id must be a Steam build number string or null")
    cache = data.get("cache_state", "unknown")
    if cache not in ("cold", "warm", "unknown"):
        raise ValueError(f"{platform}: cache_state must be cold, warm, or unknown")
    launch = data.get("process_created")
    ready = data.get("menu_ready")
    process = read_bounds(launch, "process_created") if launch is not None else None
    menu = read_bounds(ready, "menu_ready") if ready is not None else None
    if process is not None and menu is not None and menu.latest_ns <= process.earliest_ns:
        raise ValueError(f"{platform}: menu_ready must follow process_created")
    return BootRun(build, cache, process, menu, read_waits(data.get("manual_waits"), process, menu))


def report_duration(bounds):
    if bounds is None:
        return None
    return {"min_ns": bounds.earliest_ns, "max_ns": bounds.latest_ns}


def report_run(run):
    return {
        "build_id": run.build_id,
        "cache_state": run.cache_state,
        "process_created": asdict(run.process_created) if run.process_created is not None else None,
        "menu_ready": asdict(run.menu_ready) if run.menu_ready is not None else None,
        "elapsed": report_duration(run.elapsed),
        "manual_wait": report_duration(run.manual_wait),
        "elapsed_without_manual_wait": report_duration(run.elapsed_without_manual_wait),
    }


def ratio_bounds(host, pico):
    if host is None or pico is None or host.latest_ns == 0:
        return None
    return {
        "min": pico.earliest_ns / host.latest_ns,
        "max": pico.latest_ns / host.earliest_ns if host.earliest_ns > 0 else None,
    }


def compare(host, pico):
    issues = []
    if host.build_id is None or host.build_id != pico.build_id:
        issues.append("Matching Steam build IDs are required")
    if host.cache_state == "unknown" or host.cache_state != pico.cache_state:
        issues.append("Matching known cache states are required")
    for platform, run in ((HOST, host), (PICO, pico)):
        if run.process_created is None:
            issues.append(f"{platform}: game process creation is unverified")
        if run.menu_ready is None:
            issues.append(f"{platform}: full interactive main menu is unverified")

    verdict = "unverified"
    if not issues:
        if pico.elapsed.latest_ns <= MAX_RATIO * host.elapsed.earliest_ns:
            verdict = "pass"
        elif pico.elapsed.earliest_ns > MAX_RATIO * host.elapsed.latest_ns:
            verdict = "fail"
        else:
            issues.append("The elapsed-time bounds do not resolve the 2x limit")
    return {
        "verdict": verdict,
        "acceptance_issues": issues,
        "max_pico_host_elapsed_ratio": MAX_RATIO,
        "observed_elapsed_ratio": ratio_bounds(host.elapsed, pico.elapsed),
        "observed_ratio_without_manual_wait": ratio_bounds(host.elapsed_without_manual_wait,
                                                           pico.elapsed_without_manual_wait),
        "host": report_run(host),
        "pico": report_run(pico),
    }


def load_json(path):
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON field {key!r}")
            obj[key] = value
        return obj

    with path.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_object)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("host", type=Path, help="Linux Steam Proton observation JSON")
    parser.add_argument("pico", type=Path, help="PICO observation JSON")
    opts = parser.parse_args(argv)
    try:
        host = read_run(load_json(opts.host), HOST)
        pico = read_run(load_json(opts.pico), PICO)
        report = compare(host, pico)
        print(json.dumps(report, indent=2))
    except (OSError, ValueError) as error:
        print(f"boot_compare: {error}", file=sys.stderr)
        return 2
    return {"pass": 0, "fail": 1, "unverified": 2}[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
