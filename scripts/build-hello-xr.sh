#!/usr/bin/env bash
# Build the pinned Khronos sample on Linux using the project's LLVM-MinGW.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
out=$root/build/xr
sdk=$out/sdk
sample=$sdk/src/tests/hello_xr
compiler=${LLVM_MINGW:-$root/build/fibers/toolchain}/bin/x86_64-w64-mingw32
assets=external/WinlatorXR/app/src/main/assets
mkdir -p "$sdk" "$out/math"
fetch() {
    local file=$out/$1 url=$2 sha=$3
    if [[ ! -s $file ]]; then
        curl --fail --location --retry 2 --output "$file.part" "$url"
        echo "$sha  $file.part" | sha256sum -c -
        mv "$file.part" "$file"
    fi
    echo "$sha  $file" | sha256sum -c -
}
fetch hello-sdk.tar.gz https://codeload.github.com/KhronosGroup/OpenXR-SDK-Source/tar.gz/refs/tags/release-1.1.49 \
    207452a51ec9d730742c385adb5af21fb266fa7be8090b251f76c0bd2b433c61
fetch directxmath.tar.gz https://codeload.github.com/microsoft/DirectXMath/tar.gz/refs/tags/oct2024 \
    69af50e165e8458b0422068cff24dbdaf7d649c3174f140acbb71c39f3c93716
tar -xzf "$out/hello-sdk.tar.gz" -C "$sdk" --strip-components=1 \
    OpenXR-SDK-Source-release-1.1.49/src/{tests/hello_xr,common,loader/openxr-loader.def}
tar -xzf "$out/directxmath.tar.gz" -C "$out/math" --strip-components=1 DirectXMath-oct2024/Inc
patch --batch --forward --fuzz=0 -d "$sample" -p1 < patches/hello_xr/space-pro.patch
tar --zstd -xf "$assets/contents/OXRWXR_v41.wcp" -C "$out" openxr_wxr.dll
cp tools/xr/{runtime,meter}.json "$out"
"$compiler-clang" -O2 -Wall -Wextra -std=c11 -static -shared -s -o "$out/meter.dll" \
    -Iexternal/WinlatorXR/app/src/main/cpp/OpenXR-SDK/include tools/xr/meter.c
sed 's/^LIBRARY$/LIBRARY openxr_loader.dll/' "$sdk/src/loader/openxr-loader.def" > "$out/openxr.def"
"$compiler-dlltool" -d "$out/openxr.def" -l "$out/libopenxr_loader.a"
"$compiler-clang" -O2 -Wall -Wextra -o "$out/Handshake.exe" tools/xr/handshake.c -lws2_32
cd "$out"
export compiler sample sdk root out
sources=(main logger graphicsplugin_factory graphicsplugin_d3d12 d3d_common openxr_program
         platformplugin_factory platformplugin_win32)
printf '%s\n' "${sources[@]}" | xargs -P "${JOBS:-6}" -n1 bash -ec '
    "$compiler-clang++" -std=c++17 -DNDEBUG -O2 -DXR_USE_PLATFORM_WIN32 -DXR_USE_GRAPHICS_API_D3D12 \
        -include mutex -include cassert -include cstdint -I"$root/external/WinlatorXR/app/src/main/cpp/OpenXR-SDK/include" \
        -I"$sdk/src" -I"$out/math/Inc" -I"$sample" -c "$sample/$1.cpp" -o "$1.o"' bash
"$compiler-clang++" -static -s -o hello_xr.exe "${sources[@]/%/.o}" libopenxr_loader.a \
    -ld3d12 -ldxgi -ld3dcompiler_47 -lole32 -ldxguid
