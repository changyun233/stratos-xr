#!/usr/bin/env bash
set -euo pipefail
lab=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$lab/../.." && pwd)
src=$root/build/window-texture-shadow/src/libs/vkd3d
if [[ ! -f "$src/window_texture_shadow.h" ]]; then
    printf 'Run scripts/build-window-alloc-stats.sh --texture-shadow first.\n' >&2
    exit 1
fi
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
export TMPDIR="$out"
python3 -B - "$src/command.c" "$out/record.inc" <<'PY'
import sys
from pathlib import Path

src = Path(sys.argv[1]).read_text()
first = src.index('static void d3d12_window_texture_record_copy')
last = src.index('static void d3d12_command_list_emit_render_pass_transition', first)
Path(sys.argv[2]).write_text(src[first:last].replace('\n#endif\n\nstatic void d3d12_command_list_flush',
    '\n\nstatic void d3d12_command_list_flush', 1))
PY
flags=(-std=c11 -g -O1 -Wall -Wextra -Werror -I"$src" -I"$out")
if [[ ${SANITIZE:-0} == 1 ]]; then
    flags+=(-fsanitize=address,undefined -fno-sanitize-recover=all)
fi
"${CC:-cc}" "${flags[@]}" "$lab/test.c" -o "$out/test"
ASAN_OPTIONS="${ASAN_OPTIONS:-detect_leaks=0}" "$out/test"
