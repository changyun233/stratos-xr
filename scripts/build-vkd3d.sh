#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/build/fibers/toolchain/bin:$PATH"
out=build/video
src=$out/vkd3d-src
upstream=external/Proton/vkd3d-proton
if [[ ! -e $upstream/.git || $(git -C "$upstream" rev-parse HEAD) != b5cecb26d2854208bb63d221357095168710c516 ||
      ! -f $upstream/subprojects/dxil-spirv/subprojects/dxbc-spirv/meson.build ]]; then
    echo "Run ./scripts/sync-submodules.sh --with-vkd3d-build first" >&2
    exit 1
fi
mkdir -p "$src"
rsync -a --exclude=.git --exclude=.wraplock "$upstream/" "$src/"
patch -d "$src" -p1 < patches/vkd3d-proton/turnip-rov.patch
# The mirror has no .git. Don't use the superproject's commit for the pipeline cache key.
revision=$(git -C "$upstream" rev-parse HEAD)
key=$(cat "$src/libs/vkd3d/device.c" patches/vkd3d-proton/turnip-rov.patch | sha256sum)
sed -i "s/@VCS_TAG@/${key:0:16}/g" "$src/vkd3d_build.h.in"
sed -i "s/@VCS_TAG@/${revision:0:12}-stratos-${key:0:8}/g" "$src/vkd3d_version.h.in"
sed -e 's/x86_64-w64-mingw32-/arm64ec-w64-mingw32-/g' -e "s/'x86_64'/'aarch64'/g" \
    -e 's/-gcc/-clang/g' -e 's/-g++/-clang++/g' "$src/build-win64.txt" > "$out/vkd3d-arm64ec.txt"
options=()
if [[ -e $out/proton-vkd3d/meson-private/coredata.dat ]]; then options+=(--reconfigure); fi
meson setup "${options[@]}" -Dcpp_args='-include new -include algorithm -include cstdint -include utility -include exception' \
    --buildtype release --cross-file "$out/vkd3d-arm64ec.txt" -Dstrip=true "$out/proton-vkd3d" "$src"
ninja -C "$out/proton-vkd3d" -j"${JOBS:-10}"
