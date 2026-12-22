#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
root=$(cd ../../.. && pwd)
base=$(realpath "$root/build/fibers/lifetime-current")
src=$base/fex-src
fx=$base/fexbuild
temp=$(mktemp -d "$root/build/profile-stats-test-XXXXXXXX")
export TMPDIR="$temp"
trap 'rm -rf -- "$temp"' EXIT
mkdir -p "$temp/Source/Windows/ARM64EC" "$temp/Source/Common"
cp "$src/Source/Windows/ARM64EC/Module.cpp" "$temp/Source/Windows/ARM64EC/"
patch --batch --fuzz=0 -d "$temp" -p1 < "$root/patches/fex/window-profile-stats.patch"
clang++ -std=gnu++20 -O1 -g -DARCHITECTURE_x86_64=1 -fsanitize=address,undefined \
    -fno-sanitize-recover=all -include cstring \
    -I "$temp/Source" -I "$src/Source" -I "$src/FEXCore/include" -I "$fx/include" -I "$fx/generated" \
    -I "$src/External/fmt/include" -I "$src/External/unordered_dense/include" \
    test-host.cpp "$src/Source/Common/SHMStats.cpp" -o "$temp/test-host"
ASAN_OPTIONS=detect_leaks=0 "$temp/test-host" "$temp/partial.bin" "$temp/final.bin"
python3 -B test-reader.py "$temp"
