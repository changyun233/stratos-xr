#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

usage() {
    cat <<'EOF'
Usage: ./scripts/sync-submodules.sh [OPTIONS]

Manage stratos-xr submodules without pulling ~20GB of unused desktop Proton sub-submodules.

Options:
  --base          Initialize/update WinlatorXR (with OpenXR-SDK & SDL2) and top-level Proton ONLY [default]
  --with-vkd3d    Also shallow-clone Proton's nested vkd3d-proton submodule (for Phase 2 AHB interop)
  --with-vkd3d-build  Include vkd3d-proton's DXIL translator and graphics headers
  --with-dxvk     Also shallow-clone Proton's DXVK for D3D11 interoperability
  --with-wine     Also shallow-clone Proton's nested wine submodule (for cross-compiling wineopenxr)
  --status        Show current submodule commit status and disk footprint
  -h, --help      Show this help message
EOF
}

WITH_VKD3D=0
WITH_VKD3D_BUILD=0
WITH_DXVK=0
WITH_WINE=0
SHOW_STATUS_ONLY=0

if [[ $# -eq 0 ]]; then
    : # default --base
fi

while [[ $# -gt 0 ]]; do
    case "$1" in
        --base)
            shift
            ;;
        --with-vkd3d)
            WITH_VKD3D=1
            shift
            ;;
        --with-vkd3d-build)
            WITH_VKD3D=1
            WITH_VKD3D_BUILD=1
            shift
            ;;
        --with-dxvk)
            WITH_DXVK=1
            shift
            ;;
        --with-wine)
            WITH_WINE=1
            shift
            ;;
        --status)
            SHOW_STATUS_ONLY=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

show_status() {
    echo "=== Top-level submodules ==="
    git -C "$ROOT_DIR" submodule status
    if [[ -d "$ROOT_DIR/external/Proton/.git" || -f "$ROOT_DIR/external/Proton/.git" ]]; then
        echo ""
        echo "=== Initialized nested submodules in external/Proton ==="
        git -C "$ROOT_DIR/external/Proton" submodule status | grep -v '^-' || echo "(none initialized - lightweight mode active)"
    fi
    echo ""
    echo "=== Disk usage (external/) ==="
    du -sh "$ROOT_DIR/external"/* 2>/dev/null || true
}

if [[ "$SHOW_STATUS_ONLY" -eq 1 ]]; then
    show_status
    exit 0
fi

echo "[1/2] Syncing WinlatorXR (with OpenXR-SDK & SDL2) and top-level Proton (non-recursive)..."
git -C "$ROOT_DIR" submodule sync
git -C "$ROOT_DIR" submodule update --init --recursive external/WinlatorXR
git -C "$ROOT_DIR" -c submodule.recurse=false submodule update --init external/Proton

if [[ "$WITH_VKD3D" -eq 1 ]]; then
    echo "[+] Shallow-initializing external/Proton/vkd3d-proton..."
    git -C "$ROOT_DIR/external/Proton" submodule update --init --depth 1 vkd3d-proton
    if [[ "$WITH_VKD3D_BUILD" -eq 1 ]]; then
        git -C "$ROOT_DIR/external/Proton/vkd3d-proton" submodule update --init --depth 1 --jobs 3 -- \
            khronos/SPIRV-Headers khronos/Vulkan-Headers subprojects/dxil-spirv
        dxil="$ROOT_DIR/external/Proton/vkd3d-proton/subprojects/dxil-spirv"
        git -C "$dxil" submodule update --init --depth 1 --jobs 2 -- third_party/spirv-headers subprojects/dxbc-spirv
        git -C "$dxil/subprojects/dxbc-spirv" submodule update --init --depth 1 submodules/spirv_headers
    fi
fi

if [[ "$WITH_DXVK" -eq 1 ]]; then
    echo "[+] Shallow-initializing external/Proton/dxvk..."
    git -C "$ROOT_DIR/external/Proton" submodule update --init --depth 1 dxvk
    git -C "$ROOT_DIR/external/Proton/dxvk" submodule update --init --depth 1 --jobs 4 -- \
        include/vulkan include/spirv subprojects/libdisplay-info subprojects/dxbc-spirv
    git -C "$ROOT_DIR/external/Proton/dxvk/subprojects/dxbc-spirv" submodule update --init --depth 1 submodules/spirv_headers
fi

if [[ "$WITH_WINE" -eq 1 ]]; then
    echo "[+] Shallow-initializing external/Proton/wine..."
    # Proton uses ../wine. Resolve the fork-relative URL only for this command.
    git -C "$ROOT_DIR/external/Proton" -c url.https://github.com/ValveSoftware/wine.git.insteadOf=git@github.com:changyun233/wine \
        submodule update --init --depth 1 wine
fi

echo "[2/2] Done."
show_status
