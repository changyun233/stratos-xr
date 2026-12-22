#!/usr/bin/env bash
# Compile the changed production LookupCache code against host doubles.
set -euo pipefail
lab=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$lab/../.." && pwd)
base=${1:-"$root/build/profile-causes-current/fex-src"}
candidate=${2:-"$root/patches/fex/window-private-exec-pages.patch"}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
core=FEXCore/Source/Interface/Core
mkdir -p "$work/tree/$core"
cp "$base/$core"/LookupCache.{h,cpp} "$work/tree/$core/"
awk '/^--- a\// { use = $2 ~ /\/LookupCache\.(h|cpp)$/ } use' "$candidate" |
    patch --batch --forward --fuzz=0 -p1 -d "$work/tree"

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

"${CXX:-clang++}" -std=c++20 -D_WIN32 -DARCHITECTURE_arm64ec -Wall -Wextra -Werror -Wno-unused-parameter \
    -fsanitize=address,undefined -fno-sanitize-recover=all -pthread \
    -I"$work/stubs" -I"$lab" -I"$work/tree/FEXCore/Source" -I"$base/External/unordered_dense/include" \
    "$lab/test-exec-pages.cpp" "$work/tree/$core/LookupCache.cpp" -o "$work/test-exec-pages"
ASAN_OPTIONS=detect_leaks=0 "$work/test-exec-pages"
