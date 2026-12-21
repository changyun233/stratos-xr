#!/usr/bin/env bash
# Standalone Wine PE for the private MF sample observer. Never install or launch it.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
root=$PWD
out="$root/build/mf-surfaces"
sources="$root/tools/media/mf-surfaces"
change="$root/patches/wine/mf-surface-stats.patch"
mode=${1:-build}
if (( $# > 1 )) || [[ $mode != build && $mode != --test && $mode != --offline ]]; then
    echo "Usage: $0 [--test | --offline]" >&2
    exit 2
fi
mkdir -p "$out"
run=$(mktemp -d "$out/run.XXXXXXXX")
export TMPDIR="$run/tmp" XDG_CACHE_HOME="$run/cache" PYTHONDONTWRITEBYTECODE=1
mkdir -p "$TMPDIR" "$XDG_CACHE_HOME" "$run/artifact"
echo "Working directory: $run"
if [[ $mode == --test ]]; then
    # Apply just the new observer header from the same patch used by the PE build.
    mkdir -p "$run/test-src/dlls/winegstreamer"
    awk '/^diff --git / { emit = ($4 == "b/dlls/winegstreamer/surface_stats.h") } emit' "$change" |
        patch --batch --fuzz=0 -d "$run/test-src" -p1
    inc="$run/test-src/dlls/winegstreamer"
else
    toolchain=${MF_SURFACES_TOOLCHAIN:-$root/build/fibers/toolchain/bin}
    export PATH="$toolchain:$PATH"
    for tool in arm64ec-w64-mingw32-clang x86_64-w64-mingw32-clang llvm-strip; do
        [[ -x "$toolchain/$tool" ]] || { echo "Missing $tool in $toolchain" >&2; exit 1; }
    done
    wcp=${MF_SURFACES_WCP:-$root/external/WinlatorXR/app/src/main/assets/contents/proton-11.0-2-arm64ec-wxr-vr.wcp}
    wcp_member=lib/wine/aarch64-windows/winegstreamer.dll
    tar --warning=no-unknown-keyword --zstd -xOf "$wcp" "$wcp_member" > "$TMPDIR/wcp.dll"
    echo "d77963712bb3ef8d924a28a9418b3a0ae558c05e5e31c2ca4904730a0906c5a6  $TMPDIR/wcp.dll" | sha256sum -c -
    tar --warning=no-unknown-keyword --zstd -xOf "$wcp" lib/wine/aarch64-unix/winegstreamer.so > "$TMPDIR/wcp.so"
    echo "1f16aa3cbabedc84ed312190566132ed84fac85a3fcb2aa3bdf7a8b4ecee29fb  $TMPDIR/wcp.so" | sha256sum -c -

    archive() {
        local name=$1 digest=$2 url=$3 dir
        for dir in "${MF_SURFACES_ARCHIVES:-$out/cache}" "$out/cache" "$root/build/media-input-lab/mf-diag"; do
            if [[ -f "$dir/$name" ]]; then
                echo "$digest  $dir/$name" | sha256sum --check --status || { echo "Bad digest: $dir/$name" >&2; return 1; }
                printf '%s\n' "$dir/$name"
                return
            fi
        done
        if [[ $mode == --offline ]]; then echo "Missing cached archive $name" >&2; return 1; fi
        mkdir -p "$out/cache"
        curl --fail --location --retry 2 "$url" -o "$TMPDIR/$name" || return 1
        echo "$digest  $TMPDIR/$name" | sha256sum --check --status || { echo "Bad download: $name" >&2; return 1; }
        mv "$TMPDIR/$name" "$out/cache/$name" || return 1
        printf '%s\n' "$out/cache/$name"
    }
    wine_rev=8bff4069546ee4a41154bdb7157b9adad4f9dee3
    audio_rev=07ed0c99d603443558b71a7cbf310b19936c155c
    wine_archive=$(archive wine-8bff4069.tar.gz e264dbf7e17ba06a7576a4c81585b7a9f3626c7a38662b9981b004f37e02846b \
        "https://codeload.github.com/The412Banner/proton-wine/tar.gz/$wine_rev")
    audio_archive=$(archive "directaudio-$audio_rev.tar.gz" 8901beaaf2229198daae1b020c480196b84f6664667b77e52cf1c5399305dd1e \
        "https://codeload.github.com/The412Banner/directaudio/tar.gz/$audio_rev")
    mkdir "$run/wine-src" "$run/wine-build"
    tar -xf "$wine_archive" --strip-components=1 -C "$run/wine-src"
    tar -xf "$audio_archive" --strip-components=1 -C "$run/wine-src/dlls/winedirectaudio.drv"
    (
        cd "$run/wine-src"
        patch --batch --fuzz=0 -p1 < android/patches/server_protocol.def.patch
        tools/make_requests
        tools/make_specfiles
        dlls/winevulkan/make_vulkan -x vk.xml -X video.xml
        autoreconf -if
        patch --batch --fuzz=0 -p1 < "$change"
    ) > "$run/generate.log" 2>&1
    (
        cd "$run/wine-build"
        ../wine-src/configure --enable-archs=aarch64,arm64ec --disable-tests --with-gstreamer \
            --without-x --without-wayland --without-freetype --without-fontconfig --without-alsa \
            --without-pulse --without-cups --without-dbus --without-opengl --without-vulkan --disable-win16
    ) > "$run/configure.log" 2>&1
    target=dlls/winegstreamer/aarch64-windows/winegstreamer.dll
    make -C "$run/wine-build" -j"${JOBS:-8}" "$target" > "$run/build.log" 2>&1
    candidate="$run/artifact/winegstreamer.dll"
    cp "$run/wine-build/$target" "$candidate"
    "$toolchain/llvm-strip" --strip-debug "$candidate"
    printf 'Wine builtin DLL\0' | cmp -n 17 -i 0:64 - "$candidate"
    llvm-objdump -f "$candidate" | grep -F 'file format coff-arm64x'
    for dll in "$candidate" "$TMPDIR/wcp.dll"; do
        llvm-readobj --coff-exports "$dll" | sed -n -e '/Ordinal:/p' -e '/Name:/p' > "$dll.exports"
        llvm-readobj --coff-imports "$dll" | sed -n '/Name:/p' > "$dll.import-libs"
    done
    cmp "$TMPDIR/wcp.dll.exports" "$candidate.exports"
    cmp "$TMPDIR/wcp.dll.import-libs" "$candidate.import-libs"
    "$toolchain/x86_64-w64-mingw32-clang" -std=c11 -O2 -Wall -Wextra -Werror -Wl,--no-insert-timestamp \
        "$sources/probe.c" -o "$run/artifact/MFSurfaceProbe.exe" -lmfplat -lmfuuid -ld3d11 -ldxguid -lole32 -luuid
    inc="$run/wine-src/dlls/winegstreamer"
fi
cc -std=c11 -O2 -Wall -Wextra -Werror -Wno-unused-parameter -pthread -fsanitize=address,undefined \
    -I"$inc" "$sources/test-observer.c" -o "$TMPDIR/test-observer"
# LSan cannot enumerate sandbox threads. The mock asserts each COM reference is balanced.
for setting in '' 0 true 10 1; do ASAN_OPTIONS=detect_leaks=0 "$TMPDIR/test-observer" "$setting"; done
echo "Observer self-test passed"
if [[ $mode != --test ]]; then
    (cd "$run/artifact" && sha256sum winegstreamer.dll MFSurfaceProbe.exe > sha256.txt && cat sha256.txt)
fi
