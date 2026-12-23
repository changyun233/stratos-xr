#!/usr/bin/env bash
# Offline HTML Surface 005 test. No Wine, Steam, Android device or network needed.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
sdk=external/Proton/lsteamclient/steamworks_sdk_162
win="${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin/x86_64-w64-mingw32-clang++"
flags=(-std=c++17 -O2 -Wall -Wextra -Werror -isystem "$sdk")

echo "Checking the Win64 vtable against the Steamworks SDK"
"$win" "${flags[@]}" -Xclang -fdump-vtable-layouts -c tools/xr/html-surface.cpp \
    -o "$work/surface.o" > "$work/vtables.txt"
python3 - "$sdk/isteamhtmlsurface.h" "$work/vtables.txt" <<'PY'
from pathlib import Path
import re
import sys

sdk, dump = (Path(f).read_text() for f in sys.argv[1:])
# MSVC emits a single deleting destructor slot ahead of the API methods.
expected = ["DeletingDestructor"] + re.findall(r"^\s*virtual\s+\w+\s+(\w+)\s*\(", sdk, re.M)
table = dump.split("VTable indices for '(anonymous namespace)::WindowsSurface'", 1)[1]
actual = re.findall(r"^\s*\d+ \| .*?WindowsSurface::(\w+)\(", table, re.M)
if expected != actual:
    raise SystemExit(f"HTML Surface slot mismatch\nSDK: {expected}\nWin64: {actual}")
print(f"Matched {len(actual)} Windows vtable slots")
PY

echo "Testing the offline Android mailbox and callbacks with a virtual clock"
clang++ "${flags[@]}" -Itests/html-surface -Itools/xr -g -pthread \
    -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer \
    tests/html-surface/lifecycle.cpp -o "$work/lifecycle"
timeout 10 "$work/lifecycle"
clang++ -std=c++17 -O2 -Wall -Wextra -Werror -isystem external/Proton/lsteamclient/steamworks_sdk_156 \
    -Itests/html-surface -Itools/xr -g -pthread -fsanitize=address,undefined -fno-sanitize-recover=all \
    tests/html-surface/client.cpp -o "$work/client"
timeout 10 "$work/client"
