#!/usr/bin/env bash
# Compile the production LookupCache implementation against host doubles.
set -euo pipefail
lab=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$lab/../.." && pwd)
baseline=${1:-"$root/build/fibers/lifetime-current/fex-src"}
src=FEXCore/Source
unit=Interface/Core/LookupCache.cpp
mkdir -p "$root/build/layout-lab"
work=$(mktemp -d "$root/build/layout-lab/layout-test.XXXXXXXX")
mkdir -p "$work/fex-src/$src/Interface/Core"
cp "$baseline/$src"/Interface/Core/LookupCache.{cpp,h} "$work/fex-src/$src/Interface/Core/"
patch --batch --forward --fuzz=0 -p1 -d "$work/fex-src" < "$root/patches/fex/arm64ec-l1-reservation.patch"
export TMPDIR="$work"

headers=(
    Interface/Context/Context.h FEXCore/Utils/Allocator.h FEXCore/Utils/LogManager.h
    FEXCore/HLE/SyscallHandler.h FEXCore/Utils/SHMStats.h FEXCore/Utils/WritePriorityMutex.h
    FEXCore/fextl/map.h FEXCore/fextl/memory_resource.h FEXCore/fextl/robin_map.h
    FEXCore/fextl/robin_set.h FEXCore/fextl/vector.h
)
for header in "${headers[@]}"; do
    mkdir -p "$work/stubs/$(dirname "$header")"
    printf '#pragma once\n#include "layout-test-fixture.h"\n' > "$work/stubs/$header"
done

check_lookup_layout() {
    local variant=$1 tree=$2 compact=$3 guest_bits=$4
    shift 4
    "${CXX:-c++}" -std=c++20 -Wall -Wextra -Werror -Wno-unused-parameter -pthread \
        -I"$work/stubs" -I"$lab" -I"$tree/$src" -DTEST_COMPACT="$compact" -DTEST_GUEST_BITS="$guest_bits" \
        "$@" "$lab/test-layout.cpp" "$tree/$src/$unit" -o "$work/$variant"
    printf '%s\n' "$variant"
    "$work/$variant"
}

check_lookup_layout original-arm64ec "$baseline" 0 36 -D_WIN32 -DARCHITECTURE_arm64ec
check_lookup_layout candidate-arm64ec "$work/fex-src" 1 36 -D_WIN32 -DARCHITECTURE_arm64ec
check_lookup_layout candidate-wow64 "$work/fex-src" 0 32 -D_WIN32
check_lookup_layout candidate-linux "$work/fex-src" 0 36
