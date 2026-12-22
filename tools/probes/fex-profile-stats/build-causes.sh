#!/usr/bin/env bash
set -euo pipefail
lab=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$lab/../../.." && pwd)
base=$(realpath "$root/build/profile-stats-current")
toolchain=$root/build/fibers/toolchain/bin
baseline_sha=b4553cf045e194830f7cd78a4c26e34de8c283286b347967c5d539bd32d35092
candidate_sha=d59019586f7b653c289a4ff32905037a79f1ff99bcf29d9e18d35197b9ac810b
printf '%s  %s\n' "$baseline_sha" "$base/fexbuild/Bin/libarm64ecfex.dll" | sha256sum --check --status
out=$(mktemp -d "$root/build/profile-causes-XXXXXXXX")
mkdir -p "$out/fex-src"
export PATH="$toolchain:$PATH" TMPDIR="$out"
tar --exclude=.git -C "$base/fex-src" -cf - . | tar -C "$out/fex-src" -xf -
patch --batch --fuzz=0 -d "$out/fex-src" -p1 < "$root/patches/fex/window-profile-causes.patch"
cmake -G Ninja -S "$out/fex-src" -B "$out/fexbuild" \
    -DCMAKE_TOOLCHAIN_FILE="$out/fex-src/Data/CMake/toolchain_mingw.cmake" \
    -DMINGW_TRIPLE=arm64ec-w64-mingw32 -DCMAKE_BUILD_TYPE=Release -DENABLE_LTO=False \
    -DBUILD_TESTING=OFF -DENABLE_ASSERTIONS=OFF -DBUILD_FEXCONFIG=OFF -DTUNE_CPU=generic -DTUNE_ARCH=generic \
    -DFETCHCONTENT_FULLY_DISCONNECTED=ON \
    -DOVERRIDE_HASH=14c92681f4d62cf84d901460e0358de09c8847a7 -DOVERRIDE_VERSION=FEX-2610 \
    '-DCMAKE_SHARED_LINKER_FLAGS=-static -Wl,--file-alignment=4096,/mllvm:-align-loops=1,--no-insert-timestamp'
ninja -j"${JOBS:-7}" -C "$out/fexbuild" arm64ecfex
dll="$out/fexbuild/Bin/libarm64ecfex.dll"
printf 'Wine builtin DLL\0' | cmp -n 17 -i 0:64 - "$dll"
for mode in baseline candidate; do
    input="$base/fexbuild/Bin/libarm64ecfex.dll"
    if [[ $mode == candidate ]]; then input=$dll; fi
    llvm-readobj --file-headers --coff-exports --coff-imports "$input" > "$out/$mode-pe.txt"
    rg 'Machine:|FileAlignment:|SectionAlignment:|^  Name: |^  Symbol: |^  Ordinal: ' "$out/$mode-pe.txt" > "$out/$mode-abi.txt"
done
cmp "$out/baseline-abi.txt" "$out/candidate-abi.txt"
python3 -B - "$dll" <<'PY'
from pathlib import Path
import sys
data = Path(sys.argv[1]).read_bytes()
assert b"STRATOS_FEX_PROFILE_STATS\0" in data
assert "window-profile-stats-v1.bin\0".encode("utf-16-le") in data
PY
printf '%s  %s\n' "$candidate_sha" "$dll" > "$out/dll.sha256"
sha256sum --check --strict "$out/dll.sha256"
