#!/usr/bin/env bash
# Build the allocation diagnostic variant with a 32 MiB/s tail.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/build/fibers/toolchain/bin:$PATH"

out=build/window-pace-tail
src=$out/src
upstream=external/Proton/vkd3d-proton
revision=b5cecb26d2854208bb63d221357095168710c516
if [[ ! -e $upstream/.git || $(git -C "$upstream" rev-parse HEAD) != "$revision" ||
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
for name in turnip-rov window-present window-pace window-wsi; do
    patch -d "$src" --batch --forward --fuzz=0 -p1 < "patches/vkd3d-proton/$name.patch"
done
# Preserve the cache key of the paced WSI build before adding diagnostics.
key=$(cat "$src/libs/vkd3d/device.c" patches/vkd3d-proton/turnip-rov.patch | sha256sum)
sed -i "s/@VCS_TAG@/${key:0:16}/g" "$src/vkd3d_build.h.in"
sed -i "s/@VCS_TAG@/${revision:0:12}-stratos-${key:0:8}/g" "$src/vkd3d_version.h.in"
for name in window-alloc-stats window-pace-2816 window-pace-tail; do
    patch -d "$src" --batch --forward --fuzz=0 -p1 < "patches/vkd3d-proton/$name.patch"
done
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
python3 -B - "$staged" <<'PY'
from hashlib import sha256
from pathlib import Path
import sys

data = Path(sys.argv[1]).read_bytes()
markers = (b"VKD3D_WINDOW_PRESENT", b"VKD3D_WINDOW_PACE", b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_ALLOC_STATS")
if not data.startswith(b"MZ") or any(marker + b"\0" not in data for marker in markers):
    sys.exit("Expected the paced WSI allocation diagnostic DLL")
digest = sha256(data).hexdigest()
if digest != "162094c456608f26041cf89d6907bc073fd454c167fc44d0ef154cc23be64f28":
    sys.exit(f"The tail-paced allocation diagnostic build does not match the pinned hash: {digest}")
PY
mv -fT "$staged" "$out/d3d12core.dll"
sha256sum "$out/d3d12core.dll"
