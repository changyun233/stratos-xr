#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
bin="${LLVM_MINGW_BIN:-../../../build/fibers/toolchain/bin}"
mkdir -p out
export TMPDIR="$PWD/out"
exe=out/StratosFexProfileProbe.exe
"$bin/x86_64-w64-mingw32-clang" -std=c11 -O2 -Wall -Wextra -Werror -ffreestanding \
    -fno-stack-protector -nostdlib -Wl,-e,mainCRTStartup,--subsystem,console,--no-insert-timestamp \
    probe.c leaves.S -lkernel32 -o "$exe"
"$bin/llvm-readobj" --file-headers --coff-imports "$exe" > out/headers.txt
grep -q 'Machine: IMAGE_FILE_MACHINE_AMD64' out/headers.txt
test "$(awk '/^  Name: / {print tolower($2)}' out/headers.txt)" = kernel32.dll
python3 -B check.py --self-test
sha256sum "$exe"
