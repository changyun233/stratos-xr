#!/usr/bin/env bash
# Build a standalone DEX for validation. Optionally apply the overlay to a prepared quad-XR source copy.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
sdk=${ANDROID_SDK_ROOT:-$root/build/android-sdk}
if [[ -f $root/build/android-sdk/platforms/android-34/android.jar ]]; then
    sdk=$root/build/android-sdk
fi
out=$root/build/direct-game-loading
mkdir -p "$out"
stage=$(mktemp -d "$out/stage.XXXXXX")
trap 'rm -rf "$stage"' EXIT
android=$sdk/platforms/android-34/android.jar
sources=(tools/android/DirectGameLoadingSession.java tools/android/DirectGameLoading.java)
javac --release 8 -Xlint:all,-options -Werror -cp "$android" -d "$stage" "${sources[@]}"
mapfile -d '' classes < <(find "$stage" -name '*.class' -print0)
"$sdk/build-tools/35.0.0/d8" --min-api 28 --lib "$android" --output "$stage" "${classes[@]}"
mv -f "$stage/classes.dex" "$out/classes.dex"

if (( $# == 1 )); then
    work=$(realpath -- "$1")
    if [[ $work != "$root"/build/* || -e $work/.git ]]; then
        echo 'Pass an isolated quad-XR build copy under build/.' >&2
        exit 2
    fi
    target=app/src/main/java/com/winlator/xr
    patch --batch --forward --fuzz=0 -d "$work" -p1 < patches/winlatorxr/direct-game-loading.patch
    cp "${sources[@]}" "$work/$target/"
elif (( $# > 1 )); then
    echo 'Usage: build-direct-game-loading.sh [isolated-quad-XR-build-copy]' >&2
    exit 2
fi
