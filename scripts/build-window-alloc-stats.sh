#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/build/fibers/toolchain/bin:$PATH"

out=build/window-alloc-stats
scratch=0
scratch_variant=
case "$#:${1-}" in
    0:) ;;
    1:--scratch-stats) out=build/window-scratch-stats; scratch=1 ;;
    1:--cmdpool-trim) out=build/window-cmdpool-trim; scratch=1; scratch_variant=cmdpool-trim ;;
    1:--texture-shadow) out=build/window-texture-shadow; scratch=1; scratch_variant=texture-shadow ;;
    *) printf 'Usage: %s [--scratch-stats|--cmdpool-trim|--texture-shadow]\n' "$0" >&2; exit 2 ;;
esac
src=$out/src
upstream=external/Proton/vkd3d-proton
revision=b5cecb26d2854208bb63d221357095168710c516
if [[ -n $scratch_variant ]]; then
    upstream=build/window-scratch-stats/src
    if [[ -L build/window-scratch-stats || -L $upstream || ! -f $upstream/libs/vkd3d/window_scratch_stats.h ]]; then
        printf 'Prepare the pinned scratch build first with %s --scratch-stats.\n' "$0" >&2
        exit 1
    fi
    python3 -B - <<'PY'
from pathlib import Path
import sys

from scripts.window_1080 import SCRATCH_STATS_SHA256, sha

base = Path("build/window-scratch-stats/d3d12core.dll")
if not base.is_file() or base.is_symlink() or sha(base.read_bytes()) != SCRATCH_STATS_SHA256:
    sys.exit("Expected the pinned scratch build before preparing the diagnostic variant")
PY
elif [[ ! -e $upstream/.git || $(git -C "$upstream" rev-parse HEAD) != "$revision" ||
      ! -f $upstream/subprojects/dxil-spirv/subprojects/dxbc-spirv/meson.build ]]; then
    printf 'Expected the pinned local vkd3d-proton source and initialized build dependencies.\n' >&2
    exit 1
fi
for path in build "$out" "$src" "$out/obj" "$out/arm64ec.txt"; do
    if [[ -L $path ]]; then
        printf 'Expected an isolated build path: %s\n' "$path" >&2
        exit 1
    fi
done
mkdir -p "$src"
rsync -a --checksum --delete --exclude=.git --exclude=.wraplock "$upstream/" "$src/"
if [[ -n $scratch_variant ]]; then
    patch -d "$src" --batch --forward --fuzz=0 -p1 < "patches/vkd3d-proton/window-$scratch_variant.patch"
else
    for name in turnip-rov window-present window-pace window-wsi; do
        patch -d "$src" --batch --forward --fuzz=0 -p1 < "patches/vkd3d-proton/$name.patch"
    done
    # Preserve the cache key of the paced WSI build before adding diagnostics.
    key=$(cat "$src/libs/vkd3d/device.c" patches/vkd3d-proton/turnip-rov.patch | sha256sum)
    sed -i "s/@VCS_TAG@/${key:0:16}/g" "$src/vkd3d_build.h.in"
    sed -i "s/@VCS_TAG@/${revision:0:12}-stratos-${key:0:8}/g" "$src/vkd3d_version.h.in"
    patch -d "$src" --batch --forward --fuzz=0 -p1 < patches/vkd3d-proton/window-alloc-stats.patch
    if (( scratch )); then
        patch -d "$src" --batch --forward --fuzz=0 -p1 < patches/vkd3d-proton/window-scratch-stats.patch
    fi
fi
sed -e 's/x86_64-w64-mingw32-/arm64ec-w64-mingw32-/g' -e "s/'x86_64'/'aarch64'/g" \
    -e 's/-gcc/-clang/g' -e 's/-g++/-clang++/g' "$src/build-win64.txt" > "$out/arm64ec.txt"

options=()
if [[ -e $out/obj/meson-private/coredata.dat ]]; then options+=(--reconfigure); fi
meson setup "${options[@]}" --wrap-mode=nodownload --cross-file "$out/arm64ec.txt" \
    --buildtype release -Dstrip=true -Dcpp_link_args=-Wl,--no-insert-timestamp \
    -Dcpp_args='-include new -include algorithm -include cstdint -include utility -include exception' \
    "$out/obj" "$src"
ninja -C "$out/obj" -j"${JOBS:-10}" libs/d3d12core/d3d12core.dll

staged=$(mktemp "$out/d3d12core.dll.XXXXXXXX")
trap 'rm -f -- "$staged"' EXIT
cp "$out/obj/libs/d3d12core/d3d12core.dll" "$staged"
python3 -B - "$staged" "$scratch" "$scratch_variant" <<'PY'
from pathlib import Path
import sys

from scripts.window_1080 import (
    ALLOC_STATS_MARKER, ALLOC_STATS_SHA256, CMDPOOL_TRIM_ENV, CMDPOOL_TRIM_SHA256,
    SCRATCH_STATS_MARKER, SCRATCH_STATS_SHA256, TEXTURE_SHADOW_ENV, TEXTURE_SHADOW_SHA256, sha,
)

data = Path(sys.argv[1]).read_bytes()
scratch = sys.argv[2] == "1"
variant = sys.argv[3]
markers = (b"VKD3D_WINDOW_PRESENT", b"VKD3D_WINDOW_PACE", b"VKD3D_WINDOW_WSI", ALLOC_STATS_MARKER)
if (not data.startswith(b"MZ") or any(marker + b"\0" not in data for marker in markers)
        or (SCRATCH_STATS_MARKER in data) != scratch
        or (CMDPOOL_TRIM_ENV + b"\0" in data) != (variant == "cmdpool-trim")
        or (TEXTURE_SHADOW_ENV + b"\0" in data) != (variant == "texture-shadow")):
    sys.exit("Expected the paced WSI allocation diagnostic DLL")
expected = {"cmdpool-trim": CMDPOOL_TRIM_SHA256, "texture-shadow": TEXTURE_SHADOW_SHA256}.get(
    variant, SCRATCH_STATS_SHA256 if scratch else ALLOC_STATS_SHA256)
if sha(data) != expected:
    sys.exit(f"The allocation diagnostic build does not match the pinned hash: {sha(data)}")
PY
mv -fT "$staged" "$out/d3d12core.dll"
sha256sum "$out/d3d12core.dll"
