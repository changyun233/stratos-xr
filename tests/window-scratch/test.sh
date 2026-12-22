#!/usr/bin/env bash
# Exercise the actual patched writer and pool methods with host stand-ins.
set -euo pipefail
cd "$(dirname "$0")/../.."
tests=$PWD/tests/window-scratch
build=$PWD/build/window-scratch-stats
source=$build/src/libs/vkd3d
test -f "$source/window_scratch_stats.h" || {
    printf 'Run scripts/build-window-alloc-stats.sh --scratch-stats first.\n' >&2
    exit 1
}
work=$(mktemp -d "$build/test.XXXXXXXX")
trap 'rm -rf "$work"' EXIT

python3 -B - "$source" "$work" <<'PY'
from pathlib import Path
import sys

source, work = map(Path, sys.argv[1:])
memory = (source / "memory.c").read_text()
start = memory.index("_Static_assert(VKD3D_SCRATCH")
(work / "writer.inc").write_text(memory[start:memory.index("\n#endif\n", start)])
device = (source / "device.c").read_text()
start = device.index("static HRESULT d3d12_device_create_scratch_buffer")
create = device[start:device.index("static void d3d12_device_destroy_scratch_buffer", start)]
start = device.index("HRESULT d3d12_device_get_scratch_buffer")
put_start = device.index("void d3d12_device_return_scratch_buffer", start)
take = device[start:put_start]
put = device[put_start:device.index("uint64_t d3d12_device_get_descriptor_heap_gpu_va", put_start)]
assert create.index("vkd3d_window_scratch_created") > create.rindex("return hr;")
assert (take.index("min_size > pool->block_size") < take.index("pthread_mutex_lock") <
        take.index("vkd3d_window_scratch_take") < take.index("pthread_mutex_unlock"))
assert (put.index("pool->scratch_buffer_count < pool->scratch_buffer_size") <
        put.index("pool->scratch_buffers[pool->scratch_buffer_count++]") <
        put.index("vkd3d_window_scratch_put") < put.index("pthread_mutex_unlock"))
(work / "pool.inc").write_text(take + put)
PY

flags=(-std=c11 -D_GNU_SOURCE -O1 -g -Wall -Wextra -Werror -pthread -I"$work" -I"$source"
       -I"$build/src/khronos/Vulkan-Headers/include")
if [[ ${SANITIZE:-0} == 1 ]]; then
    flags+=(-fsanitize=address,undefined -fno-omit-frame-pointer)
fi
for test in writer pool; do
    "${CC:-cc}" "${flags[@]}" "$tests/test-$test.c" -o "$work/$test"
    ASAN_OPTIONS="${ASAN_OPTIONS:-detect_leaks=0}" "$work/$test"
done
