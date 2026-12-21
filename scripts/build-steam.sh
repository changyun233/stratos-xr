#!/usr/bin/env bash
# Build the x64 headless Steam host and select client libraries. No web UI.
set -euo pipefail
cd "$(dirname "$0")/.."
sysroot="${MINGW_SYSROOT:-$PWD/build/mingw/usr/x86_64-w64-mingw32}"
mkdir -p build/steam
cd build/steam
fetch() {
    if [[ ! -f $1 ]]; then
        curl -fL --retry 3 --proto '=https' --proto-redir '=https' -o "$1.part" "$3"
        echo "$2  $1.part" | sha256sum -c -
        mv "$1.part" "$1"
    else
        echo "$2  $1" | sha256sum -c -
    fi
}
rev=8c98616a68c45857c1b0fd1bc58268249b3aa3aa
fetch dock-pinned.tar.gz 9d7c6df3a551468af74d1c1e85bc3130153ed15c1e6b8aa176b36c16e6de3152 \
    "https://codeload.github.com/125hz/madeira-dock/tar.gz/$rev"
tar -xzf dock-pinned.tar.gz
src="madeira-dock-$rev"
if [[ -d $sysroot ]]; then
    llvm=https://raw.githubusercontent.com/llvm/llvm-project/llvmorg-19.1.7/compiler-rt/lib/builtins
    mkdir -p x86_64
    fetch assembly.h dc287749a96dfb58345d4ad76697fdea61ea04bace341d6c927ff17122b59064 "$llvm/assembly.h"
    fetch x86_64/chkstk.S eadb9b028c8fc2ea1c685c61f61a84bd3defe82f8441a6845b14123de3b478c5 "$llvm/x86_64/chkstk.S"
    compiler=(clang --target=x86_64-w64-mingw32 --sysroot="$sysroot" -fuse-ld=lld -nodefaultlibs)
    crt=(x86_64/chkstk.S -lmingw32 -lmoldname -lmingwex -lmsvcrt -lshell32 -luser32 -lkernel32)
else
    compiler=(x86_64-w64-mingw32-gcc)
    crt=()
fi
"${compiler[@]}" -std=c11 -O2 -Wall -Wextra -Wno-cast-function-type -mwindows -static -Wl,--strip-all \
    -o dockhost.exe "$src"/src/*.c -ladvapi32 "${crt[@]}"
cat "$src"/{LICENSE,LICENSE-EXCEPTION.md,COPYING,notices/MinGW-w64-runtime.txt,notices/LLVM.txt} >dock-notices.txt

cdn=https://client-update.akamai.steamstatic.com
fetch bins.zip 8b712b2a3412a9066b7725f4e1c5cef9a7ca5b187b6585a5b92d25d09df0ba62 \
    "$cdn/bins_win32.zip.23e34a6d4b10596a44561a5100dac5585d2517da"
fetch misc.zip 2c19b6407c1ea23351421642de14e6ab92024b160d05436e6e691978d4b11a78 \
    "$cdn/bins_misc_win32.zip.cf75dad8eda3f4e85585749c82825240e4922156"
mkdir -p client
unzip -oq bins.zip SDL3.dll video64.dll steamclient64.dll tier0_s64.dll vstdlib_s64.dll crashhandler64.dll \
    steamclient.dll tier0_s.dll vstdlib_s.dll crashhandler.dll steam.signatures \
    bin/SteamService.dll bin/SteamService.exe bin/service_{current,minimum}_versions.vdf -d client
unzip -oq misc.zip resource/sourceinit.dat steamwebrtc64.dll -d client
echo '71b391fe9f3e2006cbc81a5c75eef3eb4186012deabfdb2c8b7e8d4850ecf640  client/steamclient64.dll' | sha256sum -c -
echo 'Built build/steam/dockhost.exe and Steam client libraries'
