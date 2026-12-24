#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
out=build/vfs-cache
python3 -B scripts/window_vfs_cache.py build
cc=${ANDROID_NDK_HOME:-build/android-sdk/ndk/27.0.12077973}/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang
"$cc" -std=c11 -O2 -Wall -Wextra -Werror -Wl,-z,max-page-size=16384 tests/vfs-pico.c -o "$out/probe"
adb shell 'run-as com.winlator.cmod ls -1 files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr/MSFS2024/Packages' > "$out/names"
remote=$(adb shell 'mktemp -d /data/local/tmp/stratos-vfs.XXXXXXXX')
[[ $remote =~ ^/data/local/tmp/stratos-vfs\.[a-zA-Z0-9]{8}$ ]]
trap 'adb shell "rm -r -- $remote"' EXIT
adb push "$out"/{probe,names,libstratos_vfs_cache.so} "$remote/" >/dev/null
adb shell "cd $remote && chmod 700 probe && mkdir -p MSFS2024/Packages && ./probe init < names"
for mode in off on on off; do
    echo "$mode"
    env=""
    if [[ $mode == on ]]; then env="STRATOS_VFS_CACHE=1 LD_PRELOAD=$remote/libstratos_vfs_cache.so"; fi
    adb shell "cd $remote && $env ./probe < names"
done
