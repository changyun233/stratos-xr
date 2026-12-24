#!/usr/bin/env bash
# Compare exact Wine function bodies in a synthetic host executable.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
wine="$root/external/Proton/wine"
version=957ac7cfa4f533fe995b3cccdddf9646b25f16f0
file=dlls/ntdll/unix/virtual.c
area=$(mktemp -d)
trap 'rm -rf "$area"' EXIT
mkdir -p "$area/candidate/$(dirname "$file")"
git -C "$wine" show "$version:$file" > "$area/original.c"
cp "$area/original.c" "$area/candidate/$file"
patch --batch --silent --fuzz=0 -d "$area/candidate" -p1 \
    < "$root/patches/wine/virtual-set-vprot-uniform.patch"

python3 - "$area/original.c" "$area/candidate/$file" "$area" <<'PY'
from pathlib import Path
import re
import sys

functions = (
    "is_vprot_exec_write", "is_view_valloc", "get_host_page_vprot",
    "set_page_vprot", "set_page_vprot_bits", "get_unix_prot", "get_vprot_flags",
    "mprotect_exec", "mprotect_range", "set_vprot", "set_protection",
)
hooks = {"get_host_page_vprot": "page_reads", "get_unix_prot": "conversions"}
symbols = re.compile(r"\b(?:" + "|".join(functions) + r")\b")
for name, path in zip(("original", "candidate"), sys.argv[1:3]):
    source = Path(path).read_text()
    bodies, timed = [], []
    for function in functions:
        match = re.search(r"^static (?:inline )?\w+ " + function + r"\([^\n]*\)\n\{.*?^\}", source,
                          re.MULTILINE | re.DOTALL)
        if not match:
            raise SystemExit(f"Missing exact source definition of {function} in {path}")
        body = match[0]
        timed.append(symbols.sub(lambda m: "timed_" + name + "_" + m[0], body))
        if function in hooks:
            body = body.replace("\n{\n", f"\n{{\n    ++{hooks[function]};\n", 1)
        bodies.append(symbols.sub(lambda m: name + "_" + m[0], body))
    (Path(sys.argv[3]) / f"timed_{name}.inc").write_text("\n\n".join(timed) + "\n")
    (Path(sys.argv[3]) / f"{name}.inc").write_text("\n\n".join(bodies) + "\n")
PY

flags=()
if [[ ${1:-} == --android ]]; then
    sdk=${ANDROID_SDK_ROOT:-$root/build/android-sdk}
    CC=$sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang
    flags+=(-DTIME_VPROT)
fi
"${CC:-cc}" "${flags[@]}" -std=c11 -O2 -Wall -Wextra -Werror -I"$area" \
    "$root/tests/wine-vprot-uniform.c" -o "$area/compare"
if [[ ${1:-} == --android ]]; then
    mkdir -p "$root/build/vprot-android"
    cp "$area/compare" "$root/build/vprot-android/compare"
else
    "$area/compare"
fi
