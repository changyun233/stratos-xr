#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
sdk=$PWD/build/android-sdk
if [[ ! -d $sdk/ndk/27.0.12077973 ]]; then sdk=${ANDROID_HOME:-$sdk}; fi
ndk=${ANDROID_NDK_HOME:-$sdk/ndk/27.0.12077973}
out=build/metadata-stats
mkdir -p "$out"
"$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang" \
    -std=c11 -O2 -fPIC -shared -Wall -Wextra -Werror -Wl,-z,now,-z,relro,-z,defs \
    -Wl,--version-script=tools/android/metadata-stats.map tools/android/metadata-stats.c -o "$out/libstratos_metadata.so" -ldl
for abi in arm64ec x86_64; do
    build/fibers/toolchain/bin/"$abi"-w64-mingw32-clang -std=c11 -O2 -Wall -Wextra -Werror \
        tools/probes/open-workload.c -o "$out/open-$abi.exe"
done
