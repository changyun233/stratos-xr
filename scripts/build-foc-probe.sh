#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bin="${LLVM_MINGW_ROOT:-$PWD/build/fibers/toolchain}/bin"
out=build/foc-probe
expected=3724d3134dad75ff
steps=0
src=tools/aot/focprobe.c
flags=(-std=c11 -O2 -Wall -Wextra -Werror -fno-unroll-loops)
if [[ $# == 1 && $1 == --wide ]]; then
    out=build/foc-probe-wide
    expected=fdb9a64370ceffdf
    steps=256
    flags+=(-DPROBE_WIDE)
elif [[ $# == 1 && $1 == --partial ]]; then
    out=build/foc-probe-partial
    expected=$'9ce169e614194662\nfdb9a64370ceffdf'
    steps=256
    flags+=(-DPROBE_PARTIAL)
elif [[ $# == 1 && $1 == --large ]]; then
    out=build/foc-probe-large
    expected=e273cbb185a828c1
    steps=4096
    flags+=(-DPROBE_LARGE)
elif [[ $# != 0 ]]; then
    echo 'Usage: scripts/build-foc-probe.sh [--wide|--large|--partial]' >&2
    exit 2
fi
if (( steps )); then
    mkdir -p "$out"
    seq 0 "$((steps - 1))" | sed 's/.*/STEP(&)/' > "$out/steps.inc"
    flags+=(-I"$out")
fi
mkdir -p "$out"/{original,changed}
clang "${flags[@]}" -fsanitize=undefined -fno-sanitize-recover=all "$src" -o "$out/reference"
if [[ $out == build/foc-probe-partial ]]; then
    [[ "$("$out/reference")" == "$expected" ]]
else
    "$out/reference" | grep -x "$expected"
fi
for variant in original changed; do
    n=0
    if [[ $variant == changed ]]; then n=1; fi
    exe="$out/$variant/focprobe.exe"
    "$bin/x86_64-w64-mingw32-clang" "${flags[@]}" -DPROBE_VARIANT="$n" -ffreestanding -nostdlib \
        -fno-stack-protector "$src" -Wl,-e,entry,--no-insert-timestamp -lkernel32 -o "$exe"
    "$bin/llvm-readobj" --file-headers --coff-imports --coff-basereloc "$exe" > "$out/$variant/header.txt"
    grep -q 'IMAGE_FILE_MACHINE_AMD64' "$out/$variant/header.txt"
    grep -q 'Type: DIR64' "$out/$variant/header.txt"
    if (( steps == 4096 )); then
        "$bin/llvm-nm" --defined-only "$exe" | awk -v expected="$steps" '
            $2 == "t" && $3 ~ /^step_[0-9]+$/ { names[$3] = 1; addresses[$1] = 1 }
            END {
                if (length(names) != expected || length(addresses) != expected) {
                    print "Wrong number of distinct FOC indirect targets" > "/dev/stderr"
                    exit 1
                }
            }
        '
    fi
    sha256sum "$exe"
done
