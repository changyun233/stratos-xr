#!/usr/bin/env bash
# Compile the exact diagnostic helpers in the patch and check their numeric output.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
inc=$root/external/Proton/vkd3d-proton/khronos/Vulkan-Headers/include
if [[ ! -f $inc/vulkan/vulkan_core.h ]]; then
    printf 'Expected locally initialized Vulkan headers from the pinned vkd3d source.\n' >&2
    exit 1
fi
mkdir -p "$temp/libs/vkd3d"
awk '/^\+\+\+ b\/libs\/vkd3d\/window_pace.h$/{h=1; next}
     h && /^--- /{exit}
     h && /^\+/{print substr($0,2)}' "$root/patches/vkd3d-proton/window-pace.patch" > "$temp/pace-reference.h"
cp "$temp/pace-reference.h" "$temp/libs/vkd3d/window_pace.h"
(
    cd "$temp"
    git apply --include=libs/vkd3d/window_pace.h --include=libs/vkd3d/window_alloc_stats.h \
        "$root/patches/vkd3d-proton/window-alloc-stats.patch"
)

flags=(-std=c11 -Wall -Wextra -Werror -O2)
if [[ ${SANITIZE:-0} == 1 ]]; then
    export ASAN_OPTIONS="${ASAN_OPTIONS:+$ASAN_OPTIONS:}detect_leaks=0"
    flags+=(-fsanitize=address,undefined -fno-sanitize-recover=all)
fi
"${CC:-cc}" "${flags[@]}" -I"$temp" -I"$temp/libs/vkd3d" -I"$inc" \
    "$root/tests/test-window-alloc-stats.c" -o "$temp/check"
"$temp/check" > "$temp/sample.csv"
validator=$root/scripts/check-window-alloc-stats.py
python3 -B "$validator" --require-final "$temp/sample.csv"

sed '$d' "$temp/sample.csv" > "$temp/incomplete.csv"
python3 -B "$validator" "$temp/incomplete.csv" > /dev/null
if python3 -B "$validator" --require-final "$temp/incomplete.csv" > /dev/null 2>&1; then
    printf 'The format checker accepted a missing final row.\n' >&2
    exit 1
fi
printf '%s\n' 'sensitive-placeholder' >> "$temp/incomplete.csv"
if python3 -B "$validator" "$temp/incomplete.csv" > "$temp/error.txt" 2>&1; then
    printf 'The format checker accepted a malformed row.\n' >&2
    exit 1
fi
if rg -q 'sensitive-placeholder' "$temp/error.txt"; then
    printf 'The format checker printed input contents in a diagnostic.\n' >&2
    exit 1
fi
