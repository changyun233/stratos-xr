#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build
clang --target=x86_64-w64-mingw32 --sysroot="$PWD/build/mingw/usr/x86_64-w64-mingw32" \
    -fuse-ld=lld -std=c11 -O2 -Wall -Wextra -nostdlib -mwindows -Wl,--no-insert-timestamp,-e,mainCRTStartup \
    tools/probes/window-media.c -o build/StratosMediaProbe.exe -lkernel32

# Optional offline check with the original and patched ARM64X samples.
if [[ ${1:-} == --test ]]; then
    work=$(mktemp -d build/mf/probe-XXXXXXXX)
    trap 'rm -f "$work/sample.dll" "$work/rdata"; rmdir "$work"' EXIT
    for sample in build/mf/{,window-current/}mfmediaengine.dll; do
        exports=$(llvm-readobj --coff-exports "$sample")
        grep -q 'Name: DllGetClassObject$' <<<"$exports"
        grep -q 'Name: DllCanUnloadNow$' <<<"$exports"
        llvm-objcopy --dump-section ".rdata=$work/rdata" "$sample" "$work/sample.dll"
        result=failed
        if LC_ALL=C grep -aFq 'Queued session shutdown.' "$work/rdata"; then result=pass; fi
        printf '%s result=%s\n' "$sample" "$result"
        if [[ $sample == */window-current/* ]]; then
            [[ $result == pass ]]
        else
            [[ $result == failed ]]
        fi
    done
fi
