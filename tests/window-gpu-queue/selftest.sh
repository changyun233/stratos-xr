#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
inc=$root/external/Proton/vkd3d-proton/khronos/Vulkan-Headers/include
if [[ ! -f $inc/vulkan/vulkan_core.h ]]; then
    printf 'Expected locally initialized Vulkan headers from the pinned vkd3d source.\n' >&2
    exit 1
fi
(
    cd "$temp"
    git apply --include=libs/vkd3d/window_gpu_queue.h --include=libs/vkd3d/window_gpu_queue.inc \
        "$root/patches/vkd3d-proton/window-gpu-queue.patch"
)
flags=(-std=c11 -Wall -Wextra -Werror -Wno-missing-field-initializers)
if [[ ${SANITIZE:-0} == 1 ]]; then
    export ASAN_OPTIONS="${ASAN_OPTIONS:+$ASAN_OPTIONS:}detect_leaks=0"
    flags+=(-fsanitize=address,undefined -fno-sanitize-recover=all)
fi
"${CC:-cc}" "${flags[@]}" -I"$temp/libs/vkd3d" -I"$inc" \
    "$root/tests/window-gpu-queue/selftest.c" -o "$temp/check"
"$temp/check" "$temp/capture.csv"
summary=$root/scripts/window_gpu_queue.py
python3 -B "$summary" "$temp/capture.csv" > "$temp/summary.csv"
test "$(sed -n '2p' "$temp/summary.csv")" = "2,1,2,1,1,1,0,0,2,358"
test "$(sed -n '3p' "$temp/summary.csv")" = "3,1,0,0,0,0,0,0,,"
test "$(sed -n '5p' "$temp/summary.csv")" = "5,2,0,0,0,0,0,0,,"
sed '/^1,/d' "$temp/capture.csv" > "$temp/missing.csv"
python3 -B "$summary" "$temp/missing.csv" > "$temp/summary-missing.csv"
test "$(sed -n '2p' "$temp/summary-missing.csv")" = "2,1,2,1,0,1,1,0,,"
printf '%s\n' '1,99,135000000,0,0,0,1,9' >> "$temp/capture.csv"
if python3 -B "$summary" "$temp/capture.csv" > /dev/null 2>&1; then
    printf 'The summary accepted a batch without a frame boundary.\n' >&2
    exit 1
fi
