#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build
sysroot="${MINGW_SYSROOT:-$PWD/build/mingw/usr/x86_64-w64-mingw32}"
if [[ -d $sysroot ]]; then
    compiler=(clang --target=x86_64-w64-mingw32 --sysroot="$sysroot" -fuse-ld=lld)
else
    compiler=(x86_64-w64-mingw32-gcc)
fi
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    tools/d3d12-probe.c -o build/StratosProbe.exe -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    tools/msfs-launch.c -o build/StratosLaunch.exe -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    tools/msfs-window.c -o build/StratosWindow.exe -lshlwapi -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    -DSTRATOS_FOCUS tools/msfs-window.c -o build/StratosFocus.exe -lshlwapi -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    -DSTRATOS_VR_TOGGLE tools/msfs-window.c -o build/StratosToggleVR.exe -lshlwapi -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    -DSTRATOS_VR_TOGGLE -DSTRATOS_VR_CENTER tools/msfs-window.c -o build/StratosCenterVR.exe -lshlwapi -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    -DSTRATOS_PRESS_START tools/msfs-window.c -o build/StratosPressStart.exe -lshlwapi -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    -DSTRATOS_PRESS_CONTINUE tools/msfs-window.c -o build/StratosPressContinue.exe -lshlwapi -luser32 -lkernel32
shaders=external/Proton/vkd3d-proton/tests/shaders/sm_advanced/headers
if [[ -f "$shaders/cs_quad_vote.h" ]]; then
    "${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
        -DTEST_SM67 -I"$shaders" tools/d3d12-probe.c -o build/StratosSM67.exe -luser32 -lkernel32
fi
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    tools/context-probe.c -o build/StratosContext.exe -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    tools/context-reuse-probe.c -o build/StratosReuseProbe.exe -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    -DSTRATOS_VIEW_PROBE tools/context-reuse-probe.c -o build/StratosViewProbe.exe -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    tools/auth-probe.c -o build/StratosNetHost.exe -lwinhttp -lshell32 -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    tools/xr/steam-root.c -o build/StratosLight.exe -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    tools/xr/mirror.c -o build/StratosMirror.exe -luser32 -lkernel32
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,-e,mainCRTStartup \
    -DMIRROR_RESTORE tools/xr/mirror.c -o build/StratosRestore.exe -luser32 -lkernel32
