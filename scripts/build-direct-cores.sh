#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
sdk=${ANDROID_SDK_ROOT:-$PWD/build/android-sdk}
if [[ -d build/android-sdk/ndk/27.0.12077973 ]]; then
    sdk=$PWD/build/android-sdk
fi
cc=$sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang
out=build/direct-cores
mkdir -p "$out"
binary=$(mktemp "$out/direct-cores.XXXXXX")
trap 'rm -f "$binary"' EXIT
"$cc" -std=c11 -O2 -Wall -Wextra -Werror -Wl,-z,max-page-size=16384 \
    tools/android/direct_cores.c -llog -o "$binary"
chmod 755 "$binary"
mv -f "$binary" "$out/direct-cores"
