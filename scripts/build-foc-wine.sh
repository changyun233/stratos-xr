#!/usr/bin/env bash
# Isolated Linux host build for the FEX offline-cache probe.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
wine=$root/external/Proton/wine
revision=957ac7cfa4f533fe995b3cccdddf9646b25f16f0
toolchain=$(realpath "${LLVM_MINGW_ROOT:-$root/build/fibers/toolchain}")
jobs=${FOC_WINE_JOBS:-6}
if [[ $jobs != [1-6] || $# -ne 0 ]]; then
    echo 'Usage: FOC_WINE_JOBS=1..6 LLVM_MINGW_ROOT=/path/to/llvm-mingw scripts/build-foc-wine.sh' >&2
    exit 2
fi
if ! git -C "$wine" cat-file -e "$revision^{commit}" 2>/dev/null; then
    echo 'Pinned Wine sources are required. Run scripts/sync-submodules.sh --with-wine.' >&2
    exit 1
fi
for command in autoreconf bison flex perl python3 make aarch64-linux-gnu-gcc; do
    command -v "$command" >/dev/null || { echo "Missing build tool $command" >&2; exit 1; }
done
for arch in aarch64 arm64ec; do
    [[ -x $toolchain/bin/$arch-w64-mingw32-clang ]] ||
        { echo "Missing $arch compiler under $toolchain/bin" >&2; exit 1; }
done
export PATH="$toolchain/bin:$PATH"

mkdir -p build
out=$(mktemp -d "$root/build/foc-wine-XXXXXXXX")
echo "Wine build directory: $out"
mkdir "$out"/{src,native,arm}
printf '%s\n' "$revision" >"$out/wine.revision"
git -C "$wine" archive "$revision" | tar -xf - -C "$out/src"

phase=generate
trap 'echo "Wine build failed. See $out/$phase.log" >&2; tail -12 "$out/$phase.log" >&2' ERR
(
    cd "$out/src"
    patch --batch --forward --fuzz=0 -p1 <"$root/patches/arm64ec/wine-current-thread.patch"
    tools/make_requests
    tools/make_specfiles
    (cd dlls/winevulkan && ./make_vulkan -x vk.xml -X video.xml)
    autoreconf -if
) >"$out/$phase.log" 2>&1

options=(
    --enable-archs=aarch64,arm64ec --disable-tests --disable-win16
    --without-x --without-wayland --without-freetype --without-fontconfig
    --without-alsa --without-pulse --without-gstreamer --without-cups
    --without-dbus --without-opengl --without-vulkan --without-ffmpeg
    --without-pcap --without-gphoto --without-unwind --without-gtk
    --without-pcsclite --without-capi --without-usb --without-sdl
    --without-oss --without-netapi --without-udev --without-gssapi
    --without-gnutls --without-sane --without-gcrypt --without-krb5
    --without-opencl --without-ldap
)
modules=(
    ntdll kernel32 kernelbase ucrtbase msvcrt advapi32 sechost rpcrt4
    user32 win32u gdi32 imm32 setupapi ws2_32 shell32 wow64 wow64win
    combase ole32 oleaut32 shcore shlwapi crypt32 version bcrypt msvcp140
    apisetschema wininet comctl32 wintrust winspool.drv winhttp cfgmgr32
    winmm psapi winebus.sys netapi32 dnsapi iphlpapi msv1_0 ntoskrnl.exe
    mswsock coml2 cryptbase userenv powrprof msasn1 msacm32 dinput8
    msimg32 dhcpcsvc mpr oleacc comdlg32 windowscodecs mountmgr.sys
)
programs=(wineboot cmd services winedevice winepath explorer rundll32)
phase=native
(
    cd "$out/native"
    ../src/configure "${options[@]}"
    make -j"$jobs" __tooldeps__ nls/all
) >"$out/$phase.log" 2>&1

phase=arm
(
    cd "$out/arm"
    PKG_CONFIG_LIBDIR=/usr/aarch64-linux-gnu/lib/pkgconfig \
        ../src/configure --build=x86_64-pc-linux-gnu --host=aarch64-linux-gnu \
        --with-wine-tools="$out/native" "${options[@]}" CFLAGS=-O2 CROSSCFLAGS=-O2
    # Win32u still references framebuffer helpers in its headless configuration.
    # Scope the SONAME to the affected Unix object without changing the Wine source.
    cat >headless.mk <<'MAKEFILE'
dlls/win32u/opengl.o: private CFLAGS += -DSONAME_LIBEGL='"libEGL.so.1"'
MAKEFILE
    targets=(loader/all server/all nls/all wine)
    for module in "${modules[@]}"; do targets+=("dlls/$module/all"); done
    for program in "${programs[@]}"; do targets+=("programs/$program/all"); done
    make -f Makefile -f headless.mk -j"$jobs" "${targets[@]}"
) >"$out/$phase.log" 2>&1

phase=prefix
{
    cat >"$out/env" <<'ENV'
# Source from Bash. Applications and prefixes stay in this build directory.
foc_wine_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
export PATH="$foc_wine_dir/arm/server:$foc_wine_dir/arm/loader:$PATH"
export XDG_RUNTIME_DIR="$foc_wine_dir/run" USER=foclab LC_ALL=C
export WINEPREFIX="$foc_wine_dir/prefix" WINEARCH=win64
export WINESERVER="$foc_wine_dir/arm/server/wineserver"
export WINELOADER="$foc_wine_dir/arm/loader/wine"
export QEMU_LD_PREFIX=/usr/aarch64-linux-gnu QEMU_CPU=max,sve-max-vq=1
export PROTON_NO_NTSYNC=1 WINEESYNC=0 WINEFSYNC=0
export WINEDEBUG=-all,err+module,err+seh WINEDLLOVERRIDES='mscoree,mshtml='
ulimit -c 0
ENV
    mkdir -m 700 "$out/run" "$out/prefix"
    mkdir -p "$out/prefix/drive_c/windows/system32" "$out/prefix/dosdevices"
    ln -s ../drive_c "$out/prefix/dosdevices/c:"
    printf 'disable\n' >"$out/prefix/.update-timestamp"
    system32=$out/prefix/drive_c/windows/system32
    for module in "${modules[@]}"; do
        case $module in
            ntdll) continue ;; # The loader supplies its paired PE and Unix modules.
            *.sys|*.drv|*.exe) file=$module ;;
            *) file=$module.dll ;;
        esac
        cp "$out/arm/dlls/$module/aarch64-windows/$file" "$system32/"
    done
    for program in "${programs[@]}"; do
        cp "$out/arm/programs/$program/aarch64-windows/$program.exe" "$system32/"
    done
} >"$out/$phase.log" 2>&1

echo "Source $out/env to use this Wine build."
