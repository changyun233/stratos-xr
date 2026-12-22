#!/usr/bin/env bash
set -euo pipefail
ulimit -c 0
work=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$work/../.." && pwd)
source=$root/build/window-cmdpool-trim/src/libs/vkd3d
scratch=$(mktemp -d)
if [[ ! -f "$source/window_cmdpool.h" ]]; then
    rmdir "$scratch"
    printf 'Run scripts/build-window-alloc-stats.sh --cmdpool-trim first.\n' >&2
    exit 1
fi
trap 'rm -rf -- "$scratch"' EXIT

python3 -B - "$source/command.c" "$scratch/implementation.inc" <<'PY'
from pathlib import Path
import sys

source = Path(sys.argv[1]).read_text()
parts = []
for start, end in (
    ("static void d3d12_command_allocator_mark_trim_unsafe", "\n#endif\n\nstatic void vkd3d_waiting_fence_release_submission"),
    ("static void vkd3d_waiting_fence_release_submission", "\nstruct vkd3d_waiting_fence_sparse_bind_info"),
    ("static VkCommandBuffer d3d12_command_allocator_allocate_vk_command_buffer", "\nstatic HRESULT d3d12_command_allocator_allocate_command_buffer"),
    ("static HRESULT d3d12_command_allocator_reset_command_pool", "\nstatic void d3d12_command_allocator_free_command_buffer"),
    ("static HRESULT STDMETHODCALLTYPE d3d12_command_allocator_Reset", "\nstatic CONST_VTBL struct ID3D12CommandAllocatorVtbl"),
):
    lo = source.index(start)
    hi = source.index(end, lo)
    parts.append(source[lo:hi])
Path(sys.argv[2]).write_text("\n\n".join(parts))
PY

flags=(-std=c11 -O1 -g -Wall -Wextra -Werror -Wno-unused-parameter -I"$scratch" -I"$source")
if [[ ${SANITIZE:-0} == 1 ]]; then
    flags+=(-fsanitize=address,undefined -fno-sanitize-recover=all)
fi
"${CC:-cc}" "${flags[@]}" "$work/test.c" -o "$scratch/test"
ASAN_OPTIONS="${ASAN_OPTIONS:-detect_leaks=0}" "$scratch/test"
