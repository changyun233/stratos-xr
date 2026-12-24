#!/system/bin/sh
# Executed as the existing app UID. The host supplies a validated profile
# basename and the digests of every module exposed by run-strict.sh.
set -eu
umask 077
unset LD_PRELOAD GST_DEBUG_FILE WINE_GST_REGISTRY_DIR GST_TRACERS
export PATH=/system/bin
files="$PWD/files"
image="$files/imagefs"
home="$image/home/xuser-4"
base="$home/.wine/drive_c/stratos-xr"
profile="$home/$1"
die() { echo "mf4k: $*" >&2; exit 1; }

idle() {
    [ "$(readlink "$image/home/xuser")" = ./xuser-4 ] || die "inactive test container"
    [ -f "$home/.stratos-ui-test" ] || die "unmarked test container"
    for d in "$home" "$home/.wine" "$home/.wine/drive_c" "$base" "$profile" "$profile/plugins"; do
        [ -d "$d" ] && [ ! -L "$d" ] || die "unexpected private directory"
    done
    server=$(pidof wineserver) || die "start the idle test Wine session first"
    case "$server" in ''|*[!0-9]*) die "expected one wineserver";; esac
    # Verify the active server, never load a replacement shim.
    shim=$(awk '/\/libmap_merge_shim[.]so$/ {print $NF; exit}' "/proc/$server/maps")
    case "$shim" in /data/app/*/libmap_merge_shim.so) test -f "$shim";; *) die "missing map merge shim";; esac
    names=$(ps -A -o NAME) || die "cannot check running processes"
    printf '%s\n' "$names" | awk '
        /wineserver$/ {seen=1}
        tolower($0) ~ /(steam(webhelper|service|errorreporter)?|flightsimulator2024|stratos.*probe|stratosuitest|mfsource|mf4kprobe)[.]exe$/ {busy=1}
        tolower($0) ~ /^(flightsimulator|steamwebhelper|steamservice|mf4kprobe)([.]|$)/ {busy=1}
        END {exit !(seen && !busy)}' || die "game, Steam, probe active or process list unavailable"
}
verify() {
    actual=$(sha256sum "$1") || die "missing $1"
    [ "${actual%% *}" = "$2" ] || die "build mismatch $1"
}
idle
[ -x "$profile/audit" ] && [ ! -L "$profile/audit" ] || die "missing private registry audit"
die "missing profile digests"
if [ "$2" = prepare ]; then
    cd "$base"
    area=$(mktemp -d mfprobe.XXXXXX)
    echo "$server $area"
    exit 0
fi
[ "$server" = "$2" ] || die "Wine session changed"
bundle="$base/$3"
[ -d "$bundle" ] && [ ! -L "$bundle" ] || die "missing probe bundle"
cd "$bundle"
verify manifest.sha256 "$4"
sha256sum -c manifest.sha256 >/dev/null
work="$bundle/$5"
mkdir "$work"
wine="$files/contents/Proton/$6/bin/wine"
[ -x "$wine" ] || die "missing Proton launcher"
for lib in libandroid-sysvshm.so libevshim.so; do test -f "$image/usr/lib/$lib"; done
idle
[ "$server" = "$2" ] || die "Wine session changed"
case "${9:-0}" in
    0) unset STRATOS_MF_POOL ;;
    1) export STRATOS_MF_POOL=1 ;;
    *) die "invalid pool mode" ;;
esac
if [ "${10:-0}" = 1 ]; then
    media="$home/.window-1080/mf-204188b7a0c41dd9"
    pe=204188b7a0c41dd97e5fcb299170cf8c4351955bba9c0e8680a20a6406ff3cf8
    verify "$home/.wine/drive_c/windows/system32/winegstreamer.dll" "$pe"
    verify "$media/aarch64-windows/stratosmfpool.dll" "$pe"
    verify "$media/aarch64-unix/stratosmfpool.so" 1f16aa3cbabedc84ed312190566132ed84fac85a3fcb2aa3bdf7a8b4ecee29fb
    export WINEDLLPATH="$media"
fi
exec env LD_LIBRARY_PATH="$image/usr/lib:/system/lib64" \
    STRATOS_TEST_PRELOAD="$image/usr/lib/libandroid-sysvshm.so:$image/usr/lib/libevshim.so:$shim" \
    HOME="$home" USER=xuser TMPDIR="$image/usr/tmp" WINEPREFIX="$home/.wine" \
    PREFIX="$image/usr" PATH="/system/bin:${wine%/*}:$image/usr/bin" FONTCONFIG_PATH="$image/usr/etc/fonts" \
    WINEESYNC=1 WINEFSYNC=1 WINEDEBUG=-all,warn+mfreadwrite,warn+winegstreamer HODLL=libwow64fex.dll \
    FEX_TSOENABLED=1 FEX_MULTIBLOCK=1 FEX_MAXINST=500 WINE_GST_NO_GL=1 \
    ANDROID_SYSVSHM_SERVER="$image/usr/tmp/.sysvshm/SM0" DISPLAY=:0 WINE_NO_DUPLICATE_EXPLORER=1 \
    PROTON_DISABLE_LSTEAMCLIENT=1 'DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120' \
    /system/bin/sh "$bundle/run-strict.sh" "$profile/plugins" "$profile/audit" "$work" \
    /system/bin/sh "$bundle/inside.sh" "$bundle" "$profile/audit" "$work" "$wine" "$7" "$8"
