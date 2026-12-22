#!/usr/bin/env bash
set -euo pipefail
lab=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$lab/../../../.." && pwd)
if [[ $# != 1 ]]; then
    printf 'Usage: bash %s BUILD_DIRECTORY\n' "$0" >&2
    exit 2
fi
build=$(realpath "$1")
src=$build/fex-src
fixture=$root/tests/fex-exec-pages
work=$(mktemp -d "$root/build/private-timers-test-XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

headers=(
    Interface/Context/Context.h FEXCore/Utils/Allocator.h FEXCore/Utils/LogManager.h
    FEXCore/HLE/SyscallHandler.h FEXCore/Utils/SHMStats.h FEXCore/Utils/WritePriorityMutex.h
    FEXCore/fextl/map.h FEXCore/fextl/memory_resource.h FEXCore/fextl/robin_map.h
    FEXCore/fextl/robin_set.h FEXCore/fextl/vector.h
)
for header in "${headers[@]}"; do
    mkdir -p "$work/stubs/$(dirname "$header")"
    printf '#pragma once\n#include "exec-pages-fixture.h"\n' > "$work/stubs/$header"
done
sed -e '/^int main() {/i #include "test-work.inc"' -e '/^int main() {/a\  checkWorkCounters();' \
    "$fixture/test-exec-pages.cpp" > "$work/test-work.cpp"
test_flags=(-std=gnu++20 -fsanitize=address,undefined -fno-sanitize-recover=all -pthread)
"${CXX:-clang++}" "${test_flags[@]}" -D_WIN32 -DARCHITECTURE_arm64ec -Wall -Wextra -Werror -Wno-unused-parameter \
    -I "$work/stubs" -I "$fixture" -I "$lab" -I "$src/FEXCore/Source" -I "$src/External/unordered_dense/include" \
    "$work/test-work.cpp" "$src/FEXCore/Source/Interface/Core/LookupCache.cpp" -o "$work/test-work"
ASAN_OPTIONS=detect_leaks=0 "$work/test-work"

"${CXX:-clang++}" "${test_flags[@]}" -DARCHITECTURE_x86_64=1 -include cstring \
    -I "$src/Source" -I "$src/FEXCore/include" -I "$build/fexbuild/include" -I "$build/fexbuild/generated" \
    -I "$src/External/fmt/include" -I "$src/External/unordered_dense/include" \
    "$lab/test-abi.cpp" "$src/Source/Common/SHMStats.cpp" -o "$work/test-abi"
ASAN_OPTIONS=detect_leaks=0 "$work/test-abi" "$work/sample.bin"
PYTHONPATH="$root/tools/probes/fex-profile-stats" python3 -B - "$work/sample.bin" <<'PY'
from pathlib import Path
import struct
import sys

import read

path = Path(sys.argv[1])
data = path.read_bytes()
decoded = read.read(path, expected_pid=834)
assert len(data) == 65536 and decoded["counter_hz"] == 19_200_000
assert decoded["exec_pages"]["partial"] == 1 and decoded["exec_pages"]["caller"] == 1
assert decoded["causes"]["debug_change"] == 2 and decoded["totals"]["jit_attempt"] == 9
magic, version, length, *words = struct.unpack_from("<8sII24Q", data, 640)
assert (magic, version, length) == (b"STFXTMX1", 1, 208)
retained = [2000] + [2000 * n for n in (2, 2, 3, 2, 1, 10, 11, 12, 13, 14, 15)]
fallback = [1, 0, 0, 4, 0, 0, 20, 21, 22, 23, 24, 25]
assert words == retained + fallback
assert decoded["exec_timing"] == {
    "retained": dict(zip(read.EXEC_TIMING_COUNTERS, retained, strict=True)),
    "fallback": dict(zip(read.EXEC_TIMING_COUNTERS, fallback, strict=True)),
}
assert not any(data[624:640]) and not any(data[848:4096])
print("Private timers ABI, concurrent totals and profile reader passed")
PY
