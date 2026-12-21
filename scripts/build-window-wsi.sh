#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/build/fibers/toolchain/bin:$PATH"
# Isolated ARM64EC diagnostic. Neither the baseline nor the earlier candidates
# are inputs. All sampling is opt-in at swapchain creation.
# VKD3D_WINDOW_PRESENT=1 retains the original successful-present CSV.
# Add VKD3D_WINDOW_WSI=1 for per-role 1080p one-second summary rows.
# VKD3D_WINDOW_BLIT_TIMING=1 independently samples one GPU blit every 31 requests.
# Set VKD3D_DEBUG=info to see its "Window blit request" messages.
out=build/window-wsi-diagnostic
src=$out/src
upstream=external/Proton/vkd3d-proton
revision=b5cecb26d2854208bb63d221357095168710c516
if [[ ! -e $upstream/.git || $(git -C "$upstream" rev-parse HEAD) != "$revision" ||
      ! -f $upstream/subprojects/dxil-spirv/subprojects/dxbc-spirv/meson.build ]]; then
    echo "Run ./scripts/sync-submodules.sh --with-vkd3d-build first" >&2
    exit 1
fi
mkdir -p "$src"
rsync -a --checksum --exclude=.git --exclude=.wraplock "$upstream/" "$src/"
for name in turnip-rov window-present window-wsi; do
    patch -d "$src" --batch --forward --fuzz=0 -p1 < "patches/vkd3d-proton/$name.patch"
done
# Instrumentation changes no shader generation. Match the baseline cache key.
key=$(cat "$src/libs/vkd3d/device.c" patches/vkd3d-proton/turnip-rov.patch | sha256sum)
sed -i "s/@VCS_TAG@/${key:0:16}/g" "$src/vkd3d_build.h.in"
sed -i "s/@VCS_TAG@/${revision:0:12}-stratos-${key:0:8}/g" "$src/vkd3d_version.h.in"
sed -e 's/x86_64-w64-mingw32-/arm64ec-w64-mingw32-/g' -e "s/'x86_64'/'aarch64'/g" \
    -e 's/-gcc/-clang/g' -e 's/-g++/-clang++/g' "$src/build-win64.txt" > "$out/arm64ec.txt"
options=()
if [[ -e $out/obj/meson-private/coredata.dat ]]; then options+=(--reconfigure); fi
meson setup "${options[@]}" --wrap-mode=nodownload --cross-file "$out/arm64ec.txt" \
    --buildtype release -Dstrip=true -Dcpp_link_args=-Wl,--no-insert-timestamp \
    -Dcpp_args='-include new -include algorithm -include cstdint -include utility -include exception' \
    "$out/obj" "$src"
ninja -C "$out/obj" -j"${JOBS:-10}" libs/d3d12core/d3d12core.dll
cp "$out/obj/libs/d3d12core/d3d12core.dll" "$out/d3d12core.dll"
sha256sum "$out/d3d12core.dll"
