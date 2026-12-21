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
  --with-wine     Also shallow-clone Proton's nested wine submodule (for cross-compiling wineopenxr)
  --status        Show current submodule commit status and disk footprint
  -h, --help      Show this help message
EOF
}

WITH_VKD3D=0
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
fi

if [[ "$WITH_WINE" -eq 1 ]]; then
    echo "[+] Shallow-initializing external/Proton/wine..."
    git -C "$ROOT_DIR/external/Proton" submodule update --init --depth 1 wine
fi

echo "[2/2] Done."
show_status
