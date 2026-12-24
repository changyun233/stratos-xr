#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
temporary=$(mktemp -d)
trap 'rm -rf "$temporary"' EXIT
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror tools/android/foc_clock.c -o "$temporary/foc-clock"
python3 -B - "$temporary/foc-clock" <<'PY'
import re
import signal
import subprocess
import sys

clock = sys.argv[1]
marker = re.compile(rb"\nFOC_NATIVE_TIME=(\d+),(\d+),(\d+),(\d+),(\d+),(\d+),(\d+)\n\Z")
result = subprocess.run(
    [clock, "/bin/sh", "-c", 'printf "%s" "$1"; printf "client stderr" >&2; sleep 0.02; exit 7',
     "probe", "client stdout"], capture_output=True, check=False,
)
assert result.returncode == 7 and result.stdout == b"client stdout", result
match = marker.search(result.stderr)
assert match and result.stderr[:match.start()] == b"client stderr", result
status, elapsed_ns, user_ns, system_ns, peak_rss, minor_faults, major_faults = map(int, match.groups())
assert status == 7 and elapsed_ns >= 20_000_000 and min(user_ns, system_ns) >= 0
assert min(peak_rss, minor_faults, major_faults) >= 0 and minor_faults > 0

result = subprocess.run([clock, "/bin/sh", "-c", "kill -TERM $$"], capture_output=True, check=False)
assert result.returncode == 128 + signal.SIGTERM and not marker.search(result.stderr), result

result = subprocess.run([clock, "sh"], capture_output=True, check=False)
assert result.returncode == 2 and b"absolute executable" in result.stderr, result
print("FOC native clock host checks passed")
PY
