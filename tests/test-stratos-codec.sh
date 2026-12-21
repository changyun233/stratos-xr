#!/usr/bin/env bash
# No video decoding or device access. --ndk also verifies the actual NDK ABI.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/mf
out=$(mktemp -d "$PWD/build/mf/codec-test-XXXXXXXX")
trap 'rm -f "$out/mock" "$out/libstratos_codec.so"; rmdir "$out"' EXIT
flags=(-std=c11 -O2 -Wall -Wextra -Werror)
extra=()
if [[ ${SANITIZE:-0} == 1 ]]; then
    extra=(-fno-omit-frame-pointer -fsanitize=address,undefined)
fi
"${CC:-cc}" "${flags[@]}" "${extra[@]}" -Itests/codec-mock tests/codec-mock/test.c -o "$out/mock"
"$out/mock"
if [[ ${1:-} == --ndk ]]; then
    ndk=${ANDROID_NDK_HOME:-$PWD/build/android-sdk/ndk/27.0.12077973}
    bin="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
    "$bin/aarch64-linux-android28-clang" "${flags[@]}" -Wconversion -fPIC -shared \
        -Wl,--no-undefined,-z,max-page-size=16384 tools/media/stratos_codec.c -lmediandk \
        -o "$out/libstratos_codec.so"
    imports=$("$bin/llvm-nm" -D --undefined-only "$out/libstratos_codec.so")
    grep -q ' U AMediaCodec_createCodecByName' <<<"$imports"
    grep -q ' U AMediaCodec_getName' <<<"$imports"
    if grep -Eq ' U (AMediaCodec_createDecoderByType|avcodec_)' <<<"$imports"; then
        echo "Unexpected automatic decoder selection in hardware core" >&2
        exit 1
    fi
    echo "PASS: ARM64 API 28 NDK build and decoder imports"
fi
