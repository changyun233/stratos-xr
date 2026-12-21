#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/build/fibers/toolchain/bin:$PATH"
out=build/video
src=$out/dxvk-src
upstream=external/Proton/dxvk
if [[ ! -e $upstream/.git || $(git -C "$upstream" rev-parse HEAD) != 4ea31ab2500c3f4fb790c3c3b886112348ba32fe ]]; then
    echo "Run ./scripts/sync-submodules.sh --with-dxvk first" >&2
    exit 1
fi
# Meson creates a lock in subprojects. Keep it out of the nested checkout.
mkdir -p "$src"
rsync -a --exclude=.git --exclude=.wraplock "$upstream/" "$src/"
sed -e 's/x86_64-w64-mingw32-/arm64ec-w64-mingw32-/g' -e "s/'x86_64'/'aarch64'/g" \
    -e 's/-gcc/-clang/g' -e 's/-g++/-clang++/g' "$src/build-win64.txt" > "$out/arm64ec.txt"
meson setup -Dcpp_args='-include new -include algorithm -include cstdint -include utility' \
    --buildtype release --cross-file "$out/arm64ec.txt" -Denable_d3d8=false \
    -Denable_d3d9=false -Denable_d3d10=false -Dstrip=true "$out/proton-dxvk" "$src"
ninja -C "$out/proton-dxvk" -j"${JOBS:-10}" src/d3d11/d3d11.dll src/dxgi/dxgi.dll
