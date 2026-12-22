#!/usr/bin/env bash
set -euo pipefail
lab=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$lab/../../../.." && pwd)
exec_pages=$(realpath "${PRIVATE_TIMERS_EXEC_BASE:-$root/build/private-exec-current}")
patches="$root/patches/fex"
toolchain="$root/build/fibers/toolchain/bin"
exec_sha=03159f369a4e87c7c4ee9b6da5aaf7f229dadebdf086aac582731a98b343b63a
candidate_sha=e223995953b4ac53c4a0fcca73af097b8403ad448870bbdd3cb066e0f46b551f
printf '%s  %s\n' "$exec_sha" "$exec_pages/fexbuild/Bin/libarm64ecfex.dll" | sha256sum --check --strict

out=$(mktemp -d "$root/build/private-timers-XXXXXXXX")
printf '%s\n' "$out"
mkdir -p "$out/fex-src"
export PATH="$toolchain:$PATH" TMPDIR="$out"
tar --exclude=.git -C "$exec_pages/fex-src" -cf - . | tar -C "$out/fex-src" -xf -
patch --batch --forward --fuzz=0 -d "$out/fex-src" -p1 < "$patches/window-private-timers.patch"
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
    input="$exec_pages/fexbuild/Bin/libarm64ecfex.dll"
    if [[ $mode == candidate ]]; then input=$dll; fi
    llvm-readobj --file-headers --coff-exports --coff-imports "$input" > "$out/$mode-pe.txt"
    rg 'Machine:|FileAlignment:|SectionAlignment:|^  Name: |^  Symbol: |^  Ordinal: ' "$out/$mode-pe.txt" > "$out/$mode-abi.txt"
done
cmp "$out/baseline-abi.txt" "$out/candidate-abi.txt"
python3 -B - "$dll" <<'PY'
from pathlib import Path
import sys

data = Path(sys.argv[1]).read_bytes()
for marker in (
    b"STRATOS_FEX_EXEC_PAGES\0", b"STRATOS_FEX_PROFILE_STATS\0",
    "window-profile-stats-v1.bin\0".encode("utf-16-le"),
):
    assert marker in data, marker
PY
llvm-nm -C "$dll" > "$out/candidate-symbols.txt"
rg -q 'FEXCore::WindowProfileCauses::ExecTimers$' "$out/candidate-symbols.txt"
printf '%s  %s\n' "$candidate_sha" "$dll" > "$out/dll.sha256"
sha256sum --check --strict "$out/dll.sha256"
