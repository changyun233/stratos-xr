#!/usr/bin/env bash
# Run in the idle standalone PICO test prefix after hello_xr.
set -euo pipefail
cd "$(dirname "$0")/.."
arch=${1:-x86_64}
[[ $arch == x86_64 || $arch == arm64ec ]]
out=build/vfs-cache
python3 -B scripts/window_vfs_cache.py build
build/fibers/toolchain/bin/"$arch"-w64-mingw32-clang -std=c11 -O2 -Wall -Wextra -Werror \
        -DSTRATOS_PACKAGE_FIXTURE tools/probes/open-workload.c -o "$out/open-$arch.exe"
root=files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr/vr
area=$(adb shell -T run-as com.winlator.cmod sh -es <<'DEVICE'
set -eu
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test -f files/imagefs/home/xuser-4/.stratos-ui-test
cd files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr/vr
test -f .stratos-test
test -f .verified-stratos
pidof wineserver >/dev/null
if ps -A -o NAME | grep -Ei 'FlightSimulator2024|steamwebhelper|hello_xr|dockhost'; then exit 1; fi
mktemp -d vfs.XXXXXX
DEVICE
)
[[ $area =~ ^vfs\.[a-zA-Z0-9]{6}$ ]]
for f in open-"$arch".exe libstratos_vfs_cache.so; do
    hash=$(sha256sum "$out/$f" | cut -c1-64)
    adb shell -T run-as com.winlator.cmod sh -ec "'cd $root/$area; set -C; cat >$f; test \"\$(sha256sum $f |cut -c1-64)\" = $hash'" <"$out/$f"
done
adb shell -T run-as com.winlator.cmod sh -es "$area" "$arch" <<'DEVICE'
set -eu
dir="$PWD/files/imagefs"
proton="$PWD/files/contents/Proton/11.0-2-arm64ec-7"
p=$(pidof wineserver)
shim=$(grep -m1 libmap_merge_shim.so /proc/"$p"/maps | sed -E 's/.* (\/data\/app\/.*libmap_merge_shim.so)$/\1/')
test -f "$shim"
cd "$dir/home/xuser-4/.wine/drive_c/stratos-xr/vr/$1"
ahb="$PWD/../libstratos_turnip_ahb.so"
test -s "$ahb"
mkdir -p MSFS2024/Packages
arch=$2
for mode in 0 1; do
    echo "$arch cache=$mode"
    preload="$dir/usr/lib/libandroid-sysvshm.so:$dir/usr/lib/libevshim.so:$shim:$ahb"
    if test "$mode" = 1; then preload="$preload:$PWD/libstratos_vfs_cache.so"; fi
    env LD_LIBRARY_PATH="$dir/usr/lib:/system/lib64" LD_PRELOAD="$preload" STRATOS_VFS_CACHE="$mode" \
      HOME="$dir/home/xuser" USER=xuser TMPDIR="$dir/usr/tmp" WINEPREFIX="$dir/home/xuser/.wine" \
      PREFIX="$dir/usr" PATH="$proton/bin:$dir/usr/bin:/system/bin" FONTCONFIG_PATH="$dir/usr/etc/fonts" \
      WINEESYNC=1 WINEFSYNC=1 WINEDEBUG=-all HODLL=libwow64fex.dll FEX_TSOENABLED=1 FEX_MULTIBLOCK=1 FEX_MAXINST=500 \
      ANDROID_SYSVSHM_SERVER="$dir/usr/tmp/.sysvshm/SM0" DISPLAY=:0 WINE_NO_DUPLICATE_EXPLORER=1 \
      PROTON_DISABLE_LSTEAMCLIENT=1 'DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120' \
      "$proton/bin/wine" "$PWD/open-$arch.exe" >out.txt 2>&1 || { tail -8 out.txt; exit 3; }
    grep -E '^(exact|mixed|absent|decimal_parse),' out.txt
done
rm open-"$arch".exe libstratos_vfs_cache.so out.txt
rmdir MSFS2024/Packages MSFS2024
cd ..
rmdir "$1"
DEVICE
