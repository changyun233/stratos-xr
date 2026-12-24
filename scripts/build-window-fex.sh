#!/usr/bin/env bash
# Build a separate PE emulator from the prepared FEX 2610 / Highball tree.
set -euo pipefail
if [[ ${1:-} == core-lto ]]; then
    shift
    exec python3 -B "$(dirname "$0")/build_window_core_lto.py" "$@"
fi
cd "$(dirname "$0")/../build/fibers"
src=$(readlink -f current/fex-src)
flags=()
prefix=window
case ${1:-reuse} in
    reuse) patches=(window-debug-buffer.patch); link=window-current ;;
    view) patches=(arm64ec-foz-view.patch); link=view-current ;;
    view-tuned)
        patches=(arm64ec-foz-view.patch); link=view-tuned-current
        # Schedule the emulator for Oryon. Do not change the target ISA.
        flags=(-DCMAKE_C_FLAGS=-mtune=oryon-1 -DCMAKE_CXX_FLAGS=-mtune=oryon-1)
        ;;
    lifetime)
        patches=(arm64ec-foz-view.patch block-links-lifetime.patch)
        prefix=lifetime
        link=lifetime-current
        ;;
    helper64)
        patches=(arm64ec-foz-view.patch block-links-lifetime.patch jit-buffer-generation-limit.patch)
        prefix=helper64
        link=helper64-current
        ;;
    l1-layout)
        patches=(arm64ec-foz-view.patch block-links-lifetime.patch arm64ec-l1-reservation.patch)
        prefix=../l1-layout
        link=
        ;;
    link-stats)
        patches=(arm64ec-foz-view.patch block-links-lifetime.patch window-cache-stats.patch block-links-stats.patch)
        prefix=../link-stats
        link=
        ;;
    cache-stats)
        patches=(arm64ec-foz-view.patch block-links-lifetime.patch window-cache-stats.patch)
        prefix=../cache-stats
        link=
        ;;
    collect)
        patches=(arm64ec-foz-view.patch block-links-lifetime.patch rpmalloc-exit-collect.patch)
        prefix=../fex-collect
        link=
        flags=(-DCMAKE_SHARED_LINKER_FLAGS=-Wl,--no-insert-timestamp)
        ;;
    aot-foc|jit-scope|jit-origin|oryon-ir|oryon-jit|oryon-recycle|oryon-vol|oryon-10x)
        patches=(arm64ec-foz-view.patch block-links-lifetime.patch window-profile-stats.patch window-profile-causes.patch window-private-exec-pages.patch oryon-sve128-nogather.patch aot-bionic-fixes.patch)
        prefix=../oryon-10x
        if [[ $1 == jit-origin || $1 == jit-scope ]]; then
            patches+=(window-jit-origin.patch)
            prefix=../jit-origin
            if [[ $1 == jit-scope ]]; then
                patches+=(window-jit-scope.patch)
                prefix=../jit-scope
            fi
        fi
        if [[ $1 == aot-foc ]]; then
            patches+=(aot-foc-config.patch aot-foc-main-only.patch aot-foc-relocations.patch aot-foc-integrity.patch aot-foc-replay.patch)
            prefix=../aot-foc
        fi
        if [[ $1 == oryon-vol ]]; then
            patches+=(extended-volatile-metadata-fix.patch)
            prefix=../oryon-vol
        fi
        if [[ $1 == oryon-ir ]]; then
            patches+=(window-jit-ranges.patch window-ir.patch)
            prefix=../oryon-ir
        fi
        if [[ $1 == oryon-jit ]]; then
            patches+=(window-jit-ranges.patch)
            prefix=../oryon-jit
        fi
        if [[ $1 == oryon-recycle ]]; then
            patches+=(block-links-recycle.patch)
            prefix=../oryon-recycle
        fi
        link=
        # Schedule the emulator for Oryon Gen3 without changing the target ISA, and emit deterministic timestamps.
        flags=(-DCMAKE_C_FLAGS=-mtune=oryon-1 -DCMAKE_CXX_FLAGS=-mtune=oryon-1 -DCMAKE_SHARED_LINKER_FLAGS=-Wl,--no-insert-timestamp -DCMAKE_EXE_LINKER_FLAGS=-Wl,--no-insert-timestamp)
        ;;
    *) echo 'Usage: scripts/build-window-fex.sh [reuse|view|view-tuned|lifetime|helper64|cache-stats|link-stats|l1-layout|collect|oryon-10x|oryon-vol|oryon-recycle|oryon-jit|oryon-ir|aot-foc|jit-origin|jit-scope|core-lto]' >&2; exit 2 ;;
esac
patch_dir=$PWD/../../patches/fex
if [[ ! -f "$src/Source/Windows/ARM64EC/Module.cpp" ]] ||
   [[ $(git -C "$src" rev-parse HEAD) != 14c92681f4d62cf84d901460e0358de09c8847a7 ]] ||
   ! grep -q 'BOOL CurrentX64DebugContext' "$src/Source/Windows/ARM64EC/Module.cpp"; then
    echo "Run scripts/build-arm64ec.sh first." >&2
    exit 1
fi
export PATH="$PWD/toolchain/bin:$PATH"
out=$(mktemp -d "$PWD/$prefix-XXXXXXXX")
cp -a "$src" "$out/fex-src"
for patch in "${patches[@]}"; do
    git -C "$out/fex-src" apply "$patch_dir/$patch"
done
if [[ $prefix == ../aot-foc ]]; then
    # Keep this pair's cache format identity tied to the prepared, patched sources.
    # The prepared Highball tree carries both tracked edits and one untracked header.
    source_hash=$(
        cd "$out/fex-src"
        {
            git rev-parse HEAD
            git diff --no-ext-diff --binary HEAD
            git ls-files --others --exclude-standard -z | sort -z | xargs -0 -r sha256sum --
            arm64ec-w64-mingw32-clang --version
        } | sha256sum | cut -c1-40
    )
    flags+=("-DOVERRIDE_HASH=$source_hash")
fi
cd "$out"
cmake -G Ninja -S fex-src -B fexbuild -DCMAKE_TOOLCHAIN_FILE="$out/fex-src/Data/CMake/toolchain_mingw.cmake" \
    -DMINGW_TRIPLE=arm64ec-w64-mingw32 -DCMAKE_BUILD_TYPE=Release -DENABLE_LTO=False -DBUILD_TESTING=OFF \
    -DENABLE_ASSERTIONS=OFF -DBUILD_FEXCONFIG=OFF -DTUNE_CPU=generic -DTUNE_ARCH=generic "${flags[@]}"
if [[ $prefix == ../oryon-10x || $prefix == ../oryon-recycle || $prefix == ../aot-foc ]]; then
    ninja -j"${JOBS:-8}" -C fexbuild arm64ecfex FEXOfflineCompiler
    grep -q -- '-mtune=oryon-1' fexbuild/build.ninja
    printf 'Wine builtin DLL\0' | cmp -n 17 -i 0:64 - fexbuild/Bin/FEXOfflineCompiler64.exe
else
    ninja -j"${JOBS:-8}" -C fexbuild arm64ecfex
fi
if [[ $link == view-tuned-current ]]; then
    grep -q -- '-mtune=oryon-1' fexbuild/build.ninja
fi
if [[ $prefix == ../fex-collect ]]; then
    symbols=$(llvm-nm -u fexbuild/Source/Windows/ARM64EC/CMakeFiles/arm64ecfex.dir/Module.cpp.obj)
    if grep -Eq '(#|[[:space:]])swprintf$' <<<"$symbols"; then
        echo 'ARM64EC setup must not call the legacy ntdll swprintf.' >&2
        exit 1
    fi
fi
printf 'Wine builtin DLL\0' | cmp -n 17 -i 0:64 - fexbuild/Bin/libarm64ecfex.dll
if [[ $prefix == ../aot-foc ]]; then
    for artifact in fexbuild/Bin/{libarm64ecfex.dll,FEXOfflineCompiler64.exe}; do
        headers=$(llvm-readobj --file-headers --coff-imports "$artifact")
        grep -q 'Machine: IMAGE_FILE_MACHINE_ARM64EC (0xA641)' <<<"$headers"
        grep -q 'TimeDateStamp: .* (0x0)' <<<"$headers"
        if grep -qiE 'Name: (libc\+\+|libunwind|libwinpthread-1|libgcc_s[^ ]*)\.dll' <<<"$headers"; then
            echo "Unexpected separate toolchain runtime dependency in $artifact." >&2
            exit 1
        fi
    done
    realpath fexbuild/Bin/libarm64ecfex.dll fexbuild/Bin/FEXOfflineCompiler64.exe
    exit 0
fi
if [[ $prefix == ../jit-origin || $prefix == ../jit-scope ]]; then
    headers=$(llvm-readobj --file-headers fexbuild/Bin/libarm64ecfex.dll)
    grep -q 'Machine: IMAGE_FILE_MACHINE_ARM64EC (0xA641)' <<<"$headers"
    grep -q 'TimeDateStamp: .* (0x0)' <<<"$headers"
    realpath fexbuild/Bin/libarm64ecfex.dll
    exit 0
fi
if [[ -z $link ]]; then
    # A fresh build may have a different PE timestamp. Never displace the
    # validated rollback candidate with a build the launcher would reject.
    variant=${prefix##*/}
    key=${variant^^}
    expected=$(sed -n "s/^${key//-/_}_SHA256 = \"\([0-9a-f]\{64\}\)\"$/\1/p" "$patch_dir/../../scripts/window_fex.py")
    if [[ $expected == "$(sha256sum fexbuild/Bin/libarm64ecfex.dll | cut -d' ' -f1)" ]]; then
        ln -sfnT "${out##*/}" "../$variant-current"
    else
        echo "Build differs from pinned $variant DLL. Existing link unchanged." >&2
    fi
    realpath fexbuild/Bin/libarm64ecfex.dll
    exit 0
fi
ln -sfnT "${out##*/}" "../$link"
if [[ $link == lifetime-current || $link == helper64-current ]]; then
    printf '%s\n' "$out/fexbuild/Bin/libarm64ecfex.dll"
fi
