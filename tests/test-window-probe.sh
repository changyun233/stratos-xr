#!/usr/bin/env bash
# Test the diagnostic variant in isolation. Never replace a staged probe.
set -euo pipefail
cd "$(dirname "$0")/.."
wine=build/fibers/current
out=$(mktemp -d build/window-probe-XXXXXXXX)
trap 'rm -f "$out/mock" "$out/window.exe"; rmdir "$out"' EXIT
gcc -O2 -std=gnu11 -fshort-wchar -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -D_WIN64 -D_WIN32 -D__WINESRC__ -I"$wine/wine-build/include" -I"$wine/wine-src/include" \
    -I"$wine/wine-src" tests/window-probe.c -o "$out/mock"
"$out/mock"
clang --target=x86_64-w64-mingw32 --sysroot="${MINGW_SYSROOT:-$PWD/build/mingw/usr/x86_64-w64-mingw32}" \
    -fuse-ld=lld -std=c11 -O2 -Wall -Wextra -Werror -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    tools/msfs-window.c -o "$out/window.exe" -lshlwapi -luser32 -lkernel32
imports=$(llvm-readobj --coff-imports "$out/window.exe")
for name in EnumDisplaySettingsW GetGUIThreadInfo GetForegroundWindow; do
    grep -Fq "Symbol: $name " <<<"$imports"
done
if grep -Eq 'Symbol: (SwitchDesktop|SendInput|SetForegroundWindow|SetFocus|AttachThreadInput|ChangeDisplaySettings\w*) ' <<<"$imports"; then
    echo "Unexpected input, focus or display modification in read-only window probe" >&2
    exit 1
fi
