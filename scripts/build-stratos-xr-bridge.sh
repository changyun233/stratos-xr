#!/usr/bin/env bash
# Build StratosXR Zero-Copy OpenXR Runtime (PE stratos_xr.dll + Bionic stratos_xr.so + manifest).
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
out="$root/build/xr-bridge"
toolchain=${XR_BRIDGE_TOOLCHAIN:-$root/build/fibers/toolchain/bin}
ndk=${ANDROID_NDK_HOME:-$root/build/android-sdk/ndk/27.0.12077973}
wine_src="$root/external/Proton/wine"
ntdll_so=${XR_BRIDGE_NTDLL_SO:-$root/build/window/bionic-ntdll.so}

pe_cc="$toolchain/arm64ec-w64-mingw32-clang"
unix_cc="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"

[[ -x "$pe_cc" ]] || { echo "Missing ARM64EC clang: $pe_cc" >&2; exit 1; }
[[ -x "$unix_cc" ]] || { echo "Missing NDK clang: $unix_cc" >&2; exit 1; }
[[ -f "$ntdll_so" ]] || { echo "Missing Proton 11 Bionic ntdll.so: $ntdll_so" >&2; exit 1; }

mkdir -p "$out/aarch64-windows" "$out/aarch64-unix"

# 1. PE Half: stratos_xr.dll (ARM64EC + mandatory Wine builtin signature at offset 64)
"$pe_cc" -std=c11 -O2 -Wall -Wextra -Werror -shared -Wl,--no-insert-timestamp \
    -I"$root/bridge" \
    "$root/bridge/stratos_xr_pe.c" -luser32 \
    -o "$out/aarch64-windows/stratos_xr.dll"
printf 'Wine builtin DLL\000' | dd of="$out/aarch64-windows/stratos_xr.dll" bs=1 seek=64 conv=notrunc status=none

# 2. Unixlib Half: stratos_xr.so (Android API 28 AArch64 Bionic)
"$unix_cc" -std=c11 -O2 -fPIC -shared -Wall -Wextra -Werror \
    -Wl,-z,relro,-z,now,-z,max-page-size=16384 \
    -Wl,-soname,stratos_xr.so \
    -D__WINESRC__ -DWINE_UNIX_LIB \
    -I"$wine_src/include" \
    -I"$root/external/Proton/vkd3d-proton/khronos/Vulkan-Headers/include" \
    -I"$root/bridge" \
    "$root/bridge/stratos_xr_unix.c" \
    "$ntdll_so" -lnativewindow -ldl -llog \
    -o "$out/aarch64-unix/stratos_xr.so"

# 3. OpenXR runtime manifest JSON
cat > "$out/stratos_xr.json" <<'EOF'
{
    "file_format_version": "1.0.0",
    "runtime": {
        "name": "StratosXR Zero-Copy OpenXR Runtime",
        "library_path": "C:\\windows\\system32\\stratos_xr.dll"
    }
}
EOF

(cd "$out" && sha256sum aarch64-windows/stratos_xr.dll aarch64-unix/stratos_xr.so stratos_xr.json > sha256.txt && cat sha256.txt)
