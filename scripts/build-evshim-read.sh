#!/usr/bin/env bash
# Standalone Direct test libraries. Leave imagefs and the APK untouched.
set -euo pipefail
cd "$(dirname "$0")/.."
sdk=${ANDROID_SDK_ROOT:-$PWD/build/android-sdk}
cc=$sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang
out=build/evshim-read
cpp=external/WinlatorXR/app/src/main/cpp
mkdir -p "$out/include"
ln -sfnT "$PWD/$cpp/sdl2/include" "$out/include/SDL2"
patch --batch --fuzz=0 -o "$out/evshim.c" "$cpp/winlator/evshim.c" < patches/evshim-read-stat.patch
for variant in base candidate; do
    src=$cpp/winlator/evshim.c
    if [[ $variant == candidate ]]; then src=$out/evshim.c; fi
    "$cc" -O2 -fPIC -shared -I"$out/include" -Wl,-z,max-page-size=16384 "$src" -ldl -o "$out/$variant.so"
done
"$cc" -O2 -Wall -Werror tools/android/evshim_read.c -o "$out/read"
sha256sum "$out/"*.so
