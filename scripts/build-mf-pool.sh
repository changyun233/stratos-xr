#!/usr/bin/env bash
# Offline ARM64EC PE only. Do not deploy or replace Wine's Unix library.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
root=$PWD
if (( $# > 1 )) || [[ ${1:---offline} != --offline ]]; then
    echo "Usage: $0 [--offline]" >&2
    exit 2
fi
out="$root/build/mf-pool"
change="$root/patches/wine/window-mf-pool.patch"
toolchain=${MF_POOL_TOOLCHAIN:-$root/build/fibers/toolchain/bin}
wcp=${MF_POOL_WCP:-$root/external/WinlatorXR/app/src/main/assets/contents/proton-11.0-2-arm64ec-wxr-vr.wcp}
export PATH="$toolchain:$PATH" LC_ALL=C SOURCE_DATE_EPOCH=1704067200
for tool in arm64ec-w64-mingw32-clang llvm-strip llvm-objdump llvm-readobj; do
    [[ -x "$toolchain/$tool" ]] || { echo "Missing $tool in $toolchain" >&2; exit 1; }
done
mkdir -p "$out"
run=$(mktemp -d "$out/run.XXXXXXXX")
export TMPDIR="$run/tmp" XDG_CACHE_HOME="$run/cache" PYTHONDONTWRITEBYTECODE=1
mkdir -p "$TMPDIR" "$XDG_CACHE_HOME" "$run/artifact" "$run/wine-src" "$run/wine-build"
echo "Working directory: $run"

# Pinned to the same Wine build and PE/Unix pair as build-mf-surfaces.sh.
archive() {
    local name=$1 digest=$2 dir
    for dir in "${MF_POOL_ARCHIVES:-$out/cache}" "$out/cache" "$root/build/mf-surfaces/cache" "$root/build/media-input-lab/mf-diag"; do
        if [[ -f "$dir/$name" ]]; then
            echo "$digest  $dir/$name" | sha256sum --check --status || { echo "Bad digest: $dir/$name" >&2; return 1; }
            printf '%s\n' "$dir/$name"
            return
        fi
    done
    echo "Missing cached archive $name" >&2
    return 1
}
wine_archive=$(archive wine-8bff4069.tar.gz e264dbf7e17ba06a7576a4c81585b7a9f3626c7a38662b9981b004f37e02846b)
audio_archive=$(archive directaudio-07ed0c99d603443558b71a7cbf310b19936c155c.tar.gz 8901beaaf2229198daae1b020c480196b84f6664667b77e52cf1c5399305dd1e)
tar --warning=no-unknown-keyword --zstd -xOf "$wcp" lib/wine/aarch64-windows/winegstreamer.dll > "$TMPDIR/wcp.dll"
tar --warning=no-unknown-keyword --zstd -xOf "$wcp" lib/wine/aarch64-unix/winegstreamer.so > "$TMPDIR/wcp.so"
echo "d77963712bb3ef8d924a28a9418b3a0ae558c05e5e31c2ca4904730a0906c5a6  $TMPDIR/wcp.dll" | sha256sum -c -
echo "1f16aa3cbabedc84ed312190566132ed84fac85a3fcb2aa3bdf7a8b4ecee29fb  $TMPDIR/wcp.so" | sha256sum -c -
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
# Wine searches its installed directory before WINEDLLPATH. Both the native
# and EC export names must be unique while the public COM path stays intact.
cp "$run/wine-src/dlls/winegstreamer/"{winegstreamer,stratosmfpool}.spec
sed -i -e 's@^dlls/winegstreamer/aarch64-windows/winegstreamer.dll:@dlls/winegstreamer/aarch64-windows/stratosmfpool.dll:@' \
    -e 's@dlls/winegstreamer/winegstreamer.spec@dlls/winegstreamer/stratosmfpool.spec@g' "$run/wine-build/Makefile"
target=dlls/winegstreamer/aarch64-windows/stratosmfpool.dll
# lld hashes the unstripped objects for the CodeView GUID. Use a stable DWARF
# compilation directory so private temporary paths do not change the PE digest.
pe_flags="-g -O2 -fdebug-compilation-dir=."
make -C "$run/wine-build" -j"${JOBS:-8}" aarch64_CFLAGS="$pe_flags" arm64ec_CFLAGS="$pe_flags" \
    "$target" > "$run/build.log" 2>&1
candidate="$run/artifact/stratosmfpool.dll"
cp "$run/wine-build/$target" "$candidate"
"$toolchain/llvm-strip" --strip-debug "$candidate"
printf 'Wine builtin DLL\0' | cmp -n 17 -i 0:64 - "$candidate"
llvm-objdump -f "$candidate" | grep -F 'file format coff-arm64x'
for dll in "$candidate" "$TMPDIR/wcp.dll"; do
    llvm-readobj --coff-exports "$dll" | sed -n -e '/Ordinal:/p' -e '/Name:/p' > "$dll.exports"
    llvm-readobj --coff-imports "$dll" | sed -n '/Name:/p' > "$dll.import-libs"
    [[ -s "$dll.exports" && -s "$dll.import-libs" ]]
done
cmp "$TMPDIR/wcp.dll.exports" "$candidate.exports"
cmp "$TMPDIR/wcp.dll.import-libs" "$candidate.import-libs"
llvm-objdump -p "$candidate" | grep -F 'DLL name: stratosmfpool.dll'
(cd "$run/artifact" && sha256sum stratosmfpool.dll > sha256.txt && cat sha256.txt)
