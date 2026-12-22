#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
base=$root/build/window-paced-wsi/src
work=$(mktemp -d "$root/build/window-headroom-test-XXXXXXXX")
export TMPDIR="$work"
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/libs/vkd3d"
cp "$base/libs/vkd3d/"{memory.c,resource.c,vkd3d_private.h,window_pace.h} "$work/libs/vkd3d/"
patch --batch --fuzz=0 -d "$work" -p1 < "$root/patches/vkd3d-proton/window-headroom.patch"
cmp "$base/libs/vkd3d/window_pace.h" "$work/libs/vkd3d/window_pace.h"

python3 -B - "$base" "$work" <<'PY'
from pathlib import Path
import sys

base, work = map(Path, sys.argv[1:])
relative = "libs/vkd3d/memory.c"
old = (base / relative).read_text()
new = (work / relative).read_text()
start = new.index("static uint32_t window_headroom_shadow_spent_ms;")
end = new.index("#endif", start)
observer = new[start:end]
assert "Sleep(" not in observer and "pthread_mutex_" not in observer
(work / "observer.inc").write_text(observer)

start = new.index("    if (host_ptr)\n    {\n        hr = vkd3d_import_host_memory(")
cut = new.index("#ifdef _WIN32", start)
assert new[start:cut] in old
end = new.index("    if (FAILED(hr))", cut)
branch = new[cut:end]
keys = ("!vkd3d_is_imported_allocation(info)", "pthread_mutex_lock(&memory->budget_lock)",
        "window_pace_reserve(", "window_headroom_track(", "pthread_mutex_unlock(&memory->budget_lock)",
        "Sleep(wait_ms)", "vkd3d_window_headroom_report(", "hr = vkd3d_allocate_device_memory(")
positions = [branch.index(key) for key in keys]
assert positions == sorted(positions)
assert new.count("Sleep(") == old.count("Sleep(")
start = old.index("        hr = vkd3d_allocate_device_memory(device, memory_requirements.size", old.index("Never sleep under"))
assert new[new.index(old[start:start + 120]):] == old[start:]
PY

"${CC:-clang}" -std=c11 -O1 -g -Wall -Wextra -Werror -pthread \
    -fsanitize=address,undefined -fno-sanitize-recover=all \
    -I "$work" -I "$work/libs/vkd3d" -I "$base/include/private" \
    -I "$base/khronos/Vulkan-Headers/include" "$here/host.c" -o "$work/check"
ASAN_OPTIONS=detect_leaks=0 "$work/check"
