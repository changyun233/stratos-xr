#!/usr/bin/env bash
# Rebuild dawn-42 in an isolated tree. Never add the large release assets to Git.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
src=external/WinlatorXR
work=build/wxr
native_only=0
boot_prime_probe=0
game_loading=0
passthrough_on_demand=0
args=()
for arg in "$@"; do
    case $arg in
        --window-present) work=build/wxr-present ;;
        --window-observe) work=build/wxr-observe ;;
        --exclusive-prime) work=build/wxr-exclusive ;;
        --quad-xr) work=build/wxr-quad-xr ;;
        --game-loading) game_loading=1 ;;
        --passthrough-on-demand) passthrough_on_demand=1 ;;
        --boot-prime-probe) boot_prime_probe=1 ;;
        --native-only) native_only=1 ;;
        *) args+=("$arg") ;;
    esac
done
set -- "${args[@]}"
if (( boot_prime_probe )) && [[ $work != build/wxr-quad-xr ]]; then
    echo '--boot-prime-probe requires --quad-xr' >&2
    exit 2
fi
if (( game_loading )); then
    if [[ $work != build/wxr-quad-xr ]] || (( native_only )); then
        echo '--game-loading requires a --quad-xr APK build' >&2
        exit 2
    fi
    work=build/wxr-quad-xr-game-loading
fi
if (( passthrough_on_demand )); then
    if [[ $work != build/wxr-quad-xr ]] || (( boot_prime_probe )); then
        echo '--passthrough-on-demand requires a standalone --quad-xr build variant' >&2
        exit 2
    fi
    work=build/wxr-quad-xr-passthrough-on-demand
fi
release=build/WinlatorXR-dawn-42.apk
sha=94416eafc629a3a6a8937d0098c577b6020f7a5f9e25f47e3338d5accdf7eedb

if [[ ! -f $src/app/src/main/cpp/OpenXR-SDK/CMakeLists.txt ||
      ! -f $src/app/src/main/cpp/sdl2/CMakeLists.txt ]]; then
    if [[ $work == build/wxr-observe ]]; then
        echo 'window-observe requires the existing local OpenXR-SDK and SDL2 checkouts.' >&2
        exit 1
    fi
    ./scripts/sync-submodules.sh --base
fi
native_revisions=$(git -C "$src" submodule status)
if grep -E '^[-+U]' <<<"$native_revisions"; then
    echo 'Unexpected native dependency revision. Run ./scripts/sync-submodules.sh --base.' >&2
    exit 1
fi
if [[ -d build/android-sdk/platforms/android-34 ]]; then
    export ANDROID_HOME="$root/build/android-sdk" ANDROID_SDK_ROOT="$root/build/android-sdk"
fi
if [[ -x /usr/lib/jvm/java-17-openjdk/bin/java ]]; then
    export JAVA_HOME=/usr/lib/jvm/java-17-openjdk
fi

if (( !native_only )); then
    if [[ ! -f "$release" ]]; then
        if [[ $work == build/wxr-observe ]]; then
            echo "window-observe requires the verified local release $release." >&2
            exit 1
        fi
        curl -fL --retry 3 -C - -o "$release.part" \
            https://github.com/WinlatorXR/WinlatorXR/releases/download/winlatorxr_dawn42/WinlatorXR-dawn-42.apk
        echo "$sha  $release.part" | sha256sum -c -
        mv "$release.part" "$release"
    else
        echo "$sha  $release" | sha256sum -c -
    fi
fi
if [[ $work == build/wxr-observe ]] || (( game_loading || passthrough_on_demand )); then
    if [[ -L $work ]]; then
        echo "This variant requires a dedicated build directory at $work." >&2
        exit 1
    fi
    mkdir -p "$work"
    exec 9>"$work/.build.lock"
    flock -n 9 || { echo "A build is already running in $work." >&2; exit 1; }
else
    mkdir -p "$work"
fi
git -C "$src" ls-files --recurse-submodules -z |
    rsync -a --from0 --files-from=- --exclude='app/src/main/cpp/jniLibs/arm64-v8a/libevshim.so' "$src/" "$work/"
# Normalize the upstream CRLF sources only in the build tree.
sed -i 's/\r$//' "$work/app/src/main/"{AndroidManifest.xml,java/com/winlator/cmod/{MainActivity,ShortcutsFragment,widget/TouchpadView}.java}
cp tools/android/Stratos{SteamActivity,SessionStore,Browser,LoginUri,Touchpad}.java "$work/app/src/main/java/com/winlator/cmod/"
patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/space-pro.patch
patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/pico-ime.patch
patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/pico-window.patch
patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/fex-profile.patch
if [[ $work == build/wxr-present ]]; then
    sed -i 's/\r$//' "$work/app/src/main/"{cpp/winlator/gpu_image.c,java/com/winlator/cmod/xserver/extensions/PresentExtension.java}
    patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/window-present-lifetime.patch
    patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/window-present-stats.patch
elif [[ $work == build/wxr-exclusive ]]; then
    cp tools/android/xr_prime_pin.{h,c} "$work/app/src/main/cpp/xr/"
    patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/pico-exclusive-prime.patch
    printf '\ntarget_compile_definitions(xr PRIVATE STRATOS_EXCLUSIVE_PRIME=1)\n' >>"$work/app/src/main/cpp/CMakeLists.txt"
elif [[ $work == build/wxr-quad-xr ]] || (( game_loading || passthrough_on_demand )); then
    cp tools/android/xr_prime_pin.{h,c} "$work/app/src/main/cpp/xr/"
    cp bridge/wxr_direct_v3.h "$work/app/src/main/cpp/xr/"
    cp tools/xr_host/stratos_quad_sgsr1.{h,c} "$work/app/src/main/cpp/xr/"
    cp tools/xr_host/qcom_spacewarp_mv.{h,c} "$work/app/src/main/cpp/xr/"
    cp tools/xr_host/qcom_blockmatch_mv_spv.h "$work/app/src/main/cpp/xr/"
    patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/pico-exclusive-prime.patch
    patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/pico-quad-sr-depth.patch
    if (( boot_prime_probe )); then
        patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/pico-boot-prime.patch
    fi
    cp tools/android/StratosBlankWebView.java "$work/app/src/main/java/com/winlator/xr/"
    patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/pico-blank-webview.patch
    if (( game_loading )); then
        patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/direct-game-loading.patch
        cp tools/android/DirectGameLoading{,Session}.java "$work/app/src/main/java/com/winlator/xr/"
    fi
    if (( passthrough_on_demand )); then
        patch --batch --forward --fuzz=0 -d "$work" -p1 <patches/winlatorxr/pico-passthrough-on-demand.patch
        cp tools/xr_host/xr_passthrough.{h,c} "$work/app/src/main/cpp/xr/"
        printf '\ntarget_sources(xr PRIVATE xr/xr_passthrough.c)\n' >>"$work/app/src/main/cpp/CMakeLists.txt"
    fi
    printf '\ntarget_compile_definitions(xr PRIVATE STRATOS_EXCLUSIVE_PRIME=1)\n' >>"$work/app/src/main/cpp/CMakeLists.txt"
elif [[ $work == build/wxr-observe ]]; then
    java_src="$work/app/src/main/java/com/winlator/cmod"
    sed -i 's/\r$//' "$java_src/"{renderer/{GLRenderer,GPUImage,Texture},xserver/{Drawable,XServer,extensions/{DRI3Extension,PresentExtension,SyncExtension}}}.java
    # rsync restores tracked files. Drop the one generated source before reapplying.
    rm -f "$java_src/xserver/WindowPresentStats.java"
    patch --batch --forward --fuzz=0 --no-backup-if-mismatch -d "$work" -p1 <patches/winlatorxr/window-observe.patch
    offline=0
    for arg in "$@"; do
        if [[ $arg == --offline ]]; then offline=1; break; fi
    done
    if (( !offline )); then set -- --offline "$@"; fi
fi
if (( native_only )); then
    ndk="$root/build/android-sdk/ndk/27.0.12077973"
    toolchain="$ndk/build/cmake/android.toolchain.cmake"
    cmake_bin=/usr/bin/cmake
    ninja_bin=/usr/bin/ninja
    native_build="$root/$work/native-build-arm64"
    rm -rf "$native_build"
    "$cmake_bin" -G Ninja -S "$root/$work/app/src/main/cpp" -B "$native_build" \
        -DCMAKE_MAKE_PROGRAM="$ninja_bin" \
        -DCMAKE_TOOLCHAIN_FILE="$toolchain" \
        -DANDROID_ABI=arm64-v8a \
        -DANDROID_PLATFORM=android-28 \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
    "$cmake_bin" --build "$native_build" --target xr winlator map_merge_shim evshim -j"$(nproc)"
    echo "Native ARM64 build outputs in $native_build:"
    for lib in "$native_build/libxr.so" "$native_build/libwinlator.so" \
               "$root/$work/app/src/main/cpp/jniLibs/arm64-v8a/libmap_merge_shim.so" \
               "$root/$work/app/src/main/cpp/jniLibs/arm64-v8a/libevshim.so"; do
        [[ -f "$lib" ]] && sha256sum "$lib"
    done
    exit 0
fi
unzip -oq "$release" assets/imagefs.tzst assets/proton-9.0-{arm64ec,x86_64}.tzst -d "$work/app/src/main"
cd "$work"
./gradlew --no-configuration-cache --max-workers=6 :app:assembleDebug "$@"
apk=app/build/outputs/apk/debug/app-debug.apk
for entry in assets/imagefs.tzst assets/contents/proton-11.0-2-arm64ec-wxr-vr.wcp \
             lib/arm64-v8a/lib{xr,winlator,map_merge_shim,evshim}.so; do
    unzip -Z1 "$apk" "$entry"
done
echo "APK: $PWD/$apk"
