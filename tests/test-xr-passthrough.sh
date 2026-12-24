#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
"${CC:-cc}" -std=c11 -Wall -Wextra -Werror \
    -Iexternal/WinlatorXR/app/src/main/cpp/OpenXR-SDK/include \
    -Itools/xr_host tests/xr_passthrough_test.c tools/xr_host/xr_passthrough.c \
    -o "$tmp/xr_passthrough_test"
"$tmp/xr_passthrough_test"
