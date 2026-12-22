#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
source="$root/build/fibers/lifetime-current/fex-src"
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
allocator=External/rpmalloc/rpmalloc
module=Source/Windows/ARM64EC
mkdir -p "$out/$allocator" "$out/$module"
cp "$source/$allocator/"{rpmalloc.c,rpmalloc.h,malloc.c} "$out/$allocator/"
cp "$source/$module/Module.cpp" "$out/$module/"
patch --batch --fuzz=0 -d "$out" -p1 < "$root/patches/fex/rpmalloc-exit-collect.patch"
"${CXX:-c++}" -std=c++20 -Wall -Wextra -Werror -I"$out/$module" \
    "$root/tests/test-fex-rpmalloc-collect.cpp" -o "$out/selector"
"$out/selector"
for failed in 0 1; do
    "${CC:-cc}" -std=c11 -D_GNU_SOURCE -DENABLE_DECOMMIT=1 -DENABLE_OVERRIDE=0 -O2 -pthread \
        -DTEST_DECOMMIT_FAILURE="$failed" -Wall -Wextra -Werror -I"$out/$allocator" \
        "$root/tests/test-fex-rpmalloc-collect.c" "$out/$allocator/rpmalloc.c" \
        -Wl,--wrap=madvise -o "$out/collector-$failed"
    "$out/collector-$failed"
done
