#!/usr/bin/env bash
set -euo pipefail
lab=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$lab/../../.." && pwd)
base=$(realpath "$root/build/profile-stats-current")
fx=$base/fexbuild
temp=$(mktemp -d "$root/build/profile-causes-test-XXXXXXXX")
export TMPDIR="$temp"
trap 'rm -rf -- "$temp"' EXIT
mkdir -p "$temp/src"
tar --exclude=.git -C "$base/fex-src" -cf - . | tar -C "$temp/src" -xf -
patch --batch --fuzz=0 -d "$temp/src" -p1 < "$root/patches/fex/window-profile-causes.patch"
src=$temp/src
clang++ -std=gnu++20 -O1 -g -DARCHITECTURE_x86_64=1 -fsanitize=address,undefined \
    -fno-sanitize-recover=all -include cstring -pthread \
    -I "$src/Source" -I "$src/FEXCore/include" -I "$fx/include" -I "$fx/generated" \
    -I "$src/External/fmt/include" -I "$src/External/unordered_dense/include" \
    "$lab/test-causes.cpp" "$src/Source/Common/SHMStats.cpp" -o "$temp/test-causes"
ASAN_OPTIONS=detect_leaks=0 "$temp/test-causes" "$temp/sample.bin"
python3 -B "$lab/test-causes-reader.py" "$temp/sample.bin"
