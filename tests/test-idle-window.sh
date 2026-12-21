#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bash scripts/build-idle-window.sh
wine=build/fibers/current
out=build/idle-window
gcc -O2 -std=gnu11 -fshort-wchar -D_WIN64 -D_WIN32 -D__WINESRC__ \
    -I"$wine/wine-build/include" -I"$wine/wine-src/include" -I"$wine/wine-src" \
    tests/test-idle-window.c -o "$out/test-idle-window"
"$out/test-idle-window"
toolchain=${LLVM_MINGW:-$PWD/build/fibers/toolchain}/bin
"$toolchain/llvm-readobj" --file-headers --coff-imports "$out/StratosIdleWindow.exe" > "$out/imports.txt"
python3 - "$out/imports.txt" <<'PY'
import re
import sys
from pathlib import Path

pe = Path(sys.argv[1]).read_text()
assert "Subsystem: IMAGE_SUBSYSTEM_WINDOWS_GUI " in pe
imports = {dll.lower(): set(re.findall(r"Symbol: (\w+) ", rest))
           for dll, rest in re.findall(r"Import \{\s*Name: (\S+)([^}]*)}", pe)}
assert imports["user32.dll"] == set("""
CloseDesktop GetClassNameA GetClientRect GetForegroundWindow GetGUIThreadInfo GetLastInputInfo
GetWindowThreadProcessId IsChild IsIconic IsWindowVisible OpenDesktopA OpenInputDesktop
SetThreadDesktop SetThreadDpiAwarenessContext
""".split())
assert imports["ntdll.dll"] == {"NtCompareObjects"}
assert imports["kernel32.dll"] <= set("""
CloseHandle CreateFileA GetLastError GetTickCount GetTickCount64 QueryPerformanceCounter
QueryPerformanceFrequency SetUnhandledExceptionFilter Sleep VirtualProtect VirtualQuery WriteFile
""".split())
assert all(name in {"user32.dll", "ntdll.dll", "kernel32.dll"} or name.startswith("api-ms-win-crt-")
           for name in imports)
print("GUI subsystem and Win32 import allowlist passed")
PY
