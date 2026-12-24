#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
out=$(mktemp -d)
trap 'rm -rf -- "$out"' EXIT
"${CC:-cc}" -O2 -std=c11 -Wall -Wextra -Werror tools/media/mf-page-fault-probe.c -o "$out/probe"

for format in bgra24 nv12-60; do
    for mode in reuse heap anon; do
        "$out/probe" "$format" "$mode"
    done
done > "$out/runs"
python3 - "$out/runs" <<'PY'
import sys

with open(sys.argv[1]) as report:
    records = [dict(field.split("=") for field in line.split()) for line in report]
assert len(records) == 6
for format, frames, size in (("bgra24", 24, 33_177_600), ("nv12-60", 60, 12_441_600)):
    rows = [row for row in records if row["format"] == format]
    assert {row["mode"] for row in rows} == {"reuse", "heap", "anon"}
    assert len({row["checksum"] for row in rows}) == 1
    for row in rows:
        assert int(row["frames"]) == frames
        assert int(row["bytes_per_frame"]) == size
        assert int(row["wall_ns"]) >= 1_000_000_000
        assert all(int(row[key]) >= 0 for key in ("minor", "major"))
PY
