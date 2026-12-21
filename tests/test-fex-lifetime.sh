#!/usr/bin/env bash
# Compare the pinned FEX header with a patched copy in a separate host build.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
fex=$(realpath "${1:-$root/build/fibers/view-current/fex-src}")
candidate=$(realpath "${2:-$root/patches/fex/block-links-lifetime.patch}")
version=14c92681f4d62cf84d901460e0358de09c8847a7
header=FEXCore/include/FEXCore/fextl/memory_resource.h
mkdir -p "$root/build/fex-lifetime-test"
work=$(mktemp -d "$root/build/fex-lifetime-test/run.XXXXXXXX")
printf 'Artifacts: %s\n' "$work"

for variant in original candidate; do
    mkdir -p "$work/$variant/$(dirname "$header")"
done
git -C "$fex" show "$version:$header" > "$work/original/$header"
cmp "$work/original/$header" "$fex/$header"
cp "$work/original/$header" "$work/candidate/$header"
patch --batch --silent --fuzz=0 -p1 -d "$work/candidate" < "$candidate"

flags=(-std=c++20 -O2 -Wall -Wextra -Werror)
if [[ ${SANITIZE:-0} == 1 ]]; then
    # The fixture checks exact lifetime balance and cleans its baseline mappings.
    flags+=(-fsanitize=address,undefined -fno-omit-frame-pointer)
    export ASAN_OPTIONS="${ASAN_OPTIONS:+$ASAN_OPTIONS:}detect_leaks=0"
fi
for variant in original candidate; do
    expect=0
    if [[ $variant == candidate ]]; then expect=1; fi
    "${CXX:-c++}" "${flags[@]}" -DEXPECT_RAII="$expect" -isystem "$work/$variant/FEXCore/include" \
        -isystem "$fex/FEXCore/include" -isystem "$fex/External/fmt/include" \
        "$root/tests/test-fex-lifetime.cpp" -o "$work/$variant/check"
    "$work/$variant/check" | tee "$work/$variant/output.txt"
done
