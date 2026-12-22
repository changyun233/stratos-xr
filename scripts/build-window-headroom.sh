#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
base=$(realpath "$root/build/window-paced-wsi")
baseline_sha=2a1be4935f3318211e4ee648484f3c3f9cf01b021f6b5f88091178806f97f276
candidate_sha=7a9b384356d9d227fec1d252170ac1f7509b71af4393226b65d35752d59ec630
printf '%s  %s\n' "$baseline_sha" "$base/d3d12core.dll" | sha256sum --check --status
out=$(mktemp -d "$root/build/window-headroom-XXXXXXXX")
src=$out/src
mkdir -p "$src"
export PATH="$root/build/fibers/toolchain/bin:$PATH" TMPDIR="$out"
tar --exclude=.git --exclude=.wraplock -C "$base/src" -cf - . | tar -C "$src" -xf -
patch --batch --fuzz=0 -d "$src" -p1 < "$root/patches/vkd3d-proton/window-headroom.patch"

# The verified baseline already contains literal cache and version tags.
# Copy its templates via Meson so the isolated build makes no VCS calls.
python3 -B - "$src" <<'PY'
from pathlib import Path
import re
import shutil
import sys

root = Path(sys.argv[1])
meson = root / "meson.build"
text = meson.read_text()
assert shutil.which("cp")
for name in ("vkd3d_build", "vkd3d_version"):
    assert "@VCS_TAG@" not in (root / (name + ".h.in")).read_text()
    replacement = (f"{name} = custom_target('{name}_frozen', input: '{name}.h.in', output: '{name}.h', "
                   "command: [find_program('cp', native: true), '@INPUT@', '@OUTPUT@'])")
    text, count = re.subn(rf"(?ms)^{name} = vcs_tag\(\n.*?^  output\s*: '[^']+', fallback : '[^']+'\)", replacement, text)
    assert count == 1
meson.write_text(text)
PY

cp "$base/arm64ec.txt" "$out/arm64ec.txt"
meson setup --wrap-mode=nodownload --cross-file "$out/arm64ec.txt" \
    --buildtype release -Dstrip=true -Dcpp_link_args=-Wl,--no-insert-timestamp \
    -Dcpp_args='-include new -include algorithm -include cstdint -include utility -include exception' \
    "$out/obj" "$src"
ninja -C "$out/obj" vkd3d_build.h vkd3d_version.h
for name in vkd3d_build vkd3d_version; do
    cmp "$base/obj/$name.h" "$out/obj/$name.h"
done
ninja -C "$out/obj" -j"${JOBS:-10}" libs/d3d12core/d3d12core.dll
dll="$out/d3d12core.dll"
cp "$out/obj/libs/d3d12core/d3d12core.dll" "$dll"
for mode in baseline candidate; do
    input="$base/d3d12core.dll"
    if [[ $mode == candidate ]]; then input=$dll; fi
    llvm-readobj --file-headers --coff-exports --coff-imports "$input" > "$out/$mode-pe.txt"
    rg 'Machine:|FileAlignment:|SectionAlignment:|^  Name: |^  Symbol: |^  Ordinal: ' "$out/$mode-pe.txt" > "$out/$mode-abi.txt"
done
cmp "$out/baseline-abi.txt" "$out/candidate-abi.txt"
python3 -B - "$dll" <<'PY'
from pathlib import Path
import sys

data = Path(sys.argv[1]).read_bytes()
assert data.startswith(b"MZ")
for marker in (b"VKD3D_WINDOW_PRESENT", b"VKD3D_WINDOW_PACE", b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_HEADROOM"):
    assert marker + b"\0" in data
PY
printf '%s  %s\n' "$candidate_sha" "$dll" > "$out/dll.sha256"
sha256sum --check --strict "$out/dll.sha256"
