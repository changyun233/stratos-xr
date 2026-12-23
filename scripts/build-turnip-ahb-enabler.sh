#!/usr/bin/env bash
# Build Bionic LD_PRELOAD shim libstratos_turnip_ahb.so with Android NDK r27.
set -euo pipefail
cd "$(dirname "$0")/.."

cc="$PWD/build/android-sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
out=build/turnip-ahb
mkdir -p "$out"

"$cc" -O2 -fPIC -shared -Wall -Wextra -Werror \
    tools/android/turnip_ahb_enabler.c \
    -llog -ldl -o "$out/libstratos_turnip_ahb.so"
sha256sum "$out/libstratos_turnip_ahb.so"
