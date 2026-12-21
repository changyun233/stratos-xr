#!/usr/bin/env bash
# Requires an otherwise idle Wine session in the private window container.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
app=(adb shell -T run-as com.winlator.cmod)
base=files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr
out=build/mf/hw-source
area=$("${app[@]}" sh -es <<'DEVICE'
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test -f files/imagefs/home/xuser-4/.stratos-ui-test
p=$(pidof wineserver)
grep -q libmap_merge_shim.so /proc/"$p"/maps
if ps -A -o NAME|grep -iEq '(steam(webhelper)?|FlightSimulator2024|Stratos.*Probe|StratosUITest|MFSource)[.]exe$'; then exit 1;fi
cd files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr
mktemp -d mfsource.XXXXXX
DEVICE
)
[[ $area =~ ^mfsource\.[a-zA-Z0-9]{6}$ ]]
mkdir "$out/$area"
echo "$area"
files=("$out"/{MFSource.exe,sample.mp4} build/gst-stratos/profile/libgststratos.so)
for file in "${files[@]}";do
    name=${file##*/}
    sha=$(sha256sum "$file"|cut -c1-64)
    echo "$sha  $name" >>"$out/$area/manifest.txt"
    "${app[@]}" sh -ec "'cd $base/$area; set -C; cat > $name;test \"\$(sha256sum $name|cut -c1-64)\" = $sha'" <"$file"
done
if ! timeout 70 "${app[@]}" sh -es "$area" >"$out/$area/read.log" 2>&1 <<'DEVICE'
set -eu
dir="$PWD/files/imagefs"
proton="$PWD/files/contents/Proton/11.0-2-arm64ec-7"
p=$(pidof wineserver)
shim=$(grep -m1 libmap_merge_shim.so /proc/"$p"/maps | sed -E 's/.* (\/data\/app\/.*libmap_merge_shim.so)$/\1/')
test -f "$shim"
if ps -A -o NAME|grep -iEq '(steam(webhelper)?|FlightSimulator2024|Stratos.*Probe|StratosUITest|MFSource)[.]exe$'; then exit 1;fi
test "$(readlink "$dir/home/xuser")" = ./xuser-4
cd "$dir/home/xuser-4/.wine/drive_c/stratos-xr/$1"
test -d "$PWD" && test -f libgststratos.so
mkdir plugins
mv libgststratos.so plugins
for name in coreelements debug deinterlace videofilter app playback isomp4 typefindfunctions videoparsersbad videoconvertscale; do
    path="$dir/usr/lib/gstreamer-1.0/libgst$name.so"
    test -f "$path"
    ln -s "$path" plugins/
done
export GST_PLUGIN_SYSTEM_PATH_1_0='' GST_PLUGIN_SYSTEM_PATH=''
export GST_PLUGIN_PATH_1_0="$PWD/plugins" GST_PLUGIN_PATH="$PWD/plugins"
export GST_REGISTRY_1_0="$PWD/registry.bin" GST_REGISTRY="$PWD/registry.bin"
export STRATOS_CODEC_BINDER=1 STRATOS_CODEC_DEBUG=1
export GST_REGISTRY_FORK=no GST_DEBUG_NO_COLOR=1 GST_DEBUG='2,stratoscodec:4'
env LD_LIBRARY_PATH="$dir/usr/lib:/system/lib64" \
  LD_PRELOAD="$dir/usr/lib/libandroid-sysvshm.so:$dir/usr/lib/libevshim.so:$shim" \
  HOME="$dir/home/xuser-4" USER=xuser TMPDIR="$dir/usr/tmp" WINEPREFIX="$dir/home/xuser-4/.wine" \
  PREFIX="$dir/usr" PATH="$proton/bin:$dir/usr/bin:/system/bin" FONTCONFIG_PATH="$dir/usr/etc/fonts" \
  WINEESYNC=1 WINEFSYNC=1 WINEDEBUG=-all,warn+mfreadwrite,warn+winegstreamer HODLL=libwow64fex.dll \
  FEX_TSOENABLED=1 FEX_MULTIBLOCK=1 FEX_MAXINST=500 WINE_GST_NO_GL=1 \
  ANDROID_SYSVSHM_SERVER="$dir/usr/tmp/.sysvshm/SM0" DISPLAY=:0 WINE_NO_DUPLICATE_EXPLORER=1 \
  PROTON_DISABLE_LSTEAMCLIENT=1 'DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120' \
  "$proton/bin/wine" "$PWD/MFSource.exe"
DEVICE
then
   tail -12 "$out/$area/read.log"|cut -c1-210
   exit 1
fi
cd "$out/$area"
grep -E 'mf-source |stratoscodec' read.log|cut -c1-220|tail -18
# Creation alone is inconclusive. Require a full hardware pipeline after
# negotiation on the same process and element. Ignore the early probe instance.
awk '
    {sub(/\r$/, "")}
    /^mf-source phase=read mode=1920x1080 format=NV12$/ {reading=1; next}
    reading && /stratoscodec/ && match($0, /<stratos[0-9]+>/) {
        id=$2 substr($0,RSTART,RLENGTH)
        if (/hardware-open component=c2[.]qti[.]avc[.]decoder input=1920x1080$/) state[id]=1
        if (state[id]==1 && /hardware-output component=c2[.]qti[.]avc[.]decoder size=1920x1080 format=NV12 /) state[id]=2
        if (state[id]==2 && /hardware-eos component=c2[.]qti[.]avc[.]decoder total=60$/) eos=1
    }
    eos && /^mf-source frames=60 eos=1 result=00000000 .*step=complete$/ {complete=1}
    complete && /^mf-source shutdown=ok$/ {ok=1}
    END {exit !ok}
' read.log
