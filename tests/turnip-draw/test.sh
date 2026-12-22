#!/usr/bin/env bash
# Offline CPU oracle, parser and reproducible PE build.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
src=$repo/tools/probes/turnip-draw
cc -std=c11 -O2 -Wall -Wextra -Werror -I"$src" "$repo/tests/turnip-draw/oracle-test.c" -o "$tmp/check"
"$tmp/check" | cmp - "$src/oracle.txt"
python3 -B "$repo/tests/test_turnip_draw.py"
TURNIP_DRAW_OUT="$tmp" bash "$repo/scripts/build-turnip-draw.sh"
(cd "$tmp" && echo "77ac27aaa24252672e841e7c61abab84db1dab933611b9ae00f3ef12be7b6bac  StratosDraw.exe" | sha256sum -c -)
