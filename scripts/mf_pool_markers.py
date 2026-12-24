"""Verify sanitized MF pool snapshots without guessing pool instance identity."""

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re

_FORMATS = {12_441_600: "NV12", 33_177_600: "BGRA"}
_MAX_INPUT = 4 * 1024 * 1024
_MAX_COUNT = 2**32 - 1
_MARKER = re.compile(rb"stratos-mf-pool v=1 length=([0-9]{8}) hits=([0-9]{1,10}) "
                     rb"misses=([0-9]{1,10}) evict=([0-9]{1,10}) closed=([01])")


@dataclass(frozen=True)
class Report:
    length: int
    hits: int
    misses: int
    evict: int
    closed: bool

    def detail(self):
        requests = self.hits + self.misses
        return {**asdict(self), "requests": requests,
                "hit_share_of_counted_requests": self.hits / requests if requests else None}


def parse_markers(data: bytes) -> list[Report]:
    if len(data) > _MAX_INPUT or (data and not data.endswith(b"\n")):
        raise ValueError("Oversized or incomplete MF pool snapshot")
    reports = []
    for line_number, line in enumerate(data.split(b"\n"), 1):
        line = line.removesuffix(b"\r")
        if not line:
            continue
        match = _MARKER.fullmatch(line)
        if match is None:
            raise ValueError(f"Invalid sanitized MF pool marker on line {line_number}")
        length, hits, misses, evict, closed = map(int, match.groups())
        if length not in _FORMATS or max(hits, misses, evict) > _MAX_COUNT:
            raise ValueError(f"Unsupported MF pool field on line {line_number}")
        reports.append(Report(length, hits, misses, evict, bool(closed)))
    return reports


def summarize(inputs: list[tuple[str, bytes]]) -> dict:
    if not inputs:
        raise ValueError("Supply at least one sanitized marker snapshot")
    all_reports = set()
    snapshots = []
    for source, data in inputs:
        reports = parse_markers(data)
        all_reports.update(reports)
        snapshots.append({
            "source": source,
            "sha256": hashlib.sha256(data).hexdigest(),
            "report_lines": len(reports),
            "closed_report_lines": sum(report.closed for report in reports),
        })
    formats = {}
    for length, name in _FORMATS.items():
        observed = [report for report in all_reports if report.length == length]
        if not observed:
            continue
        closed = sorted((report for report in observed if report.closed),
                        key=lambda report: (report.hits + report.misses, report.hits, report.evict))
        best = max(observed, key=lambda report: (report.hits, report.closed, report.misses, report.evict))
        formats[name] = {
            "largest_hit_witness": best.detail(),
            "distinct_closed_reports": [report.detail() for report in closed],
            "open_reports_observed": any(not report.closed for report in observed),
        }
    return {
        "snapshots": snapshots,
        "formats": formats,
        "reuse_observed": any(report.hits for report in all_reports),
        "reuse_observed_in_closed_report": any(report.hits and report.closed for report in all_reports),
        "counts_scope": "individual marker tuples; no process, instance, frame or fallback totals",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        inputs = []
        for path in args.snapshots:
            with path.open("rb") as file:
                inputs.append((path.name, file.read(_MAX_INPUT + 1)))
        print(json.dumps(summarize(inputs), indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"MF pool marker audit rejected: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
