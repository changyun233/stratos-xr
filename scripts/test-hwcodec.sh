#!/usr/bin/env bash
# Prepare the PICO hardware-only test and synthetic reference fixtures locally.
set -euo pipefail
cd "$(dirname "$0")/.."

mode=${1:-all}
case $mode in
    all|--build-only|--fixtures-only) ;;
    *) echo 'Usage: scripts/test-hwcodec.sh [--build-only|--fixtures-only]' >&2; exit 2 ;;
esac
if (( $# > 1 )); then
    echo 'Usage: scripts/test-hwcodec.sh [--build-only|--fixtures-only]' >&2
    exit 2
fi

output=${HWCODEC_TEST_OUT:-$PWD/build/hwcodec-test}
mkdir -p "$output"
if [[ $mode != --build-only ]]; then
    python3 tools/media/test-hwcodec-fixtures.py "$output"
fi
if [[ $mode != --fixtures-only ]]; then
    ndk=${ANDROID_NDK_HOME:-$PWD/build/android-sdk/ndk/27.0.12077973}
    clang=$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang
    if [[ ! -x $clang ]]; then
        echo 'Android NDK r27 is required. Set ANDROID_NDK_HOME to its root.' >&2
        exit 1
    fi
    "$clang" -std=c11 -O2 -Wall -Wextra -Wconversion -Werror -fPIE -pie \
        tools/media/test-hwcodec.c tools/media/stratos_codec.c -lmediandk -ldl -o "$output/stratos-hwcodec-test"
fi
