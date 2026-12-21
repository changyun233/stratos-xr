#!/usr/bin/env bash
# Host-only. All synthetic entries live in a private temporary directory.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
pinned="$root/external/Proton/wine"
src="$root/build/fibers/current/wine-src"
cfg="$root/build/fibers/current/wine-build/include"
[[ -f "$cfg/config.h" ]] || { echo "Missing the prepared Wine host config.h" >&2; exit 1; }
[[ $(git -C "$pinned" rev-parse HEAD) == 957ac7cfa4f533fe995b3cccdddf9646b25f16f0 ]] || {
    echo "This source experiment targets Wine 957ac7cfa4f5" >&2; exit 1;
}
for file in dlls/ntdll/unix/{file,env}.c nls/l_intl.nls; do
    git -C "$pinned" show "HEAD:$file" | cmp - "$src/$file"
done
area=$(mktemp -d)
trap 'rm -rf "$area"' EXIT
args=(-O2 -Wno-discarded-qualifiers -fno-strict-aliasing -ffunction-sections -fdata-sections -Wwrite-strings
      -I"$cfg" -I"$src/include" -I"$src/dlls/ntdll" -I"$src/dlls/ntdll/unix"
      -D__WINESRC__ -DLTC_NO_PROTOTYPES -DLTC_SOURCE -D_NTSYSTEM_ -D_ACRTIMP=
      -DWINBASEAPI= -DWINE_UNIX_LIB -DWINE_NO_TRACE_MSGS -DWINE_NO_DEBUG_MSGS)
gcc "${args[@]}" -c "$src/dlls/ntdll/unix/env.c" -o "$area/env.o"
gcc "${args[@]}" "$root/tests/wine-dir-scan.c" "$area/env.o" -Wl,--gc-sections \
    -Wl,--wrap=readdir -Wl,--wrap=fdopendir -o "$area/check"
mkdir "$area/fixture"
cd "$area/fixture"
"$area/check" "$src/nls/l_intl.nls"
