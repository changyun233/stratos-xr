#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
root=$(cd ../../.. && pwd)
out=$root/build/host-import
ndk=${ANDROID_NDK_HOME:-$root/build/android-sdk/ndk/27.0.12077973}
cc="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
mkdir -p "$out"
"$cc" -std=c11 -O2 -Wall -Wextra -Werror probe.c -lvulkan \
    -Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384 -o "$out/host-import"
sha256sum "$out/host-import"
