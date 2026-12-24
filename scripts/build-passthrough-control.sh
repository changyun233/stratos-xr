#!/usr/bin/env bash
# Repackage only the experimental renderer in the verified local debug baseline.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
base="$root/build/boot-prime/original.apk"
candidate="$root/build/wxr-quad-xr-passthrough-on-demand/app/build/outputs/apk/debug/app-debug.apk"
tools="$root/build/android-sdk/build-tools/35.0.0"
lib=lib/arm64-v8a/libxr.so
echo "854d3dd328a65b947c7e5c60a8ae7e4eb56f8a49c8c1a2994fa79a2677bd8efd  $base" | sha256sum -c -
signer() {
    "$tools/apksigner" verify --print-certs "$1" | awk '/^Signer #1 certificate SHA-256 digest:/ { print $NF }'
}
cert=$(signer "$base")
[[ -n $cert && $(signer "$candidate") == "$cert" ]]
out=$(mktemp -d "$root/build/pt-control-XXXXXXXX")
echo "Output: $out"
cd "$out"
trap 'rm -f aligned.apk delta.apk' EXIT
mkdir -p "${lib%/*}"
unzip -p "$candidate" "$lib" > "$lib"
grep -aq 'Application passthrough paused' "$lib"
python3 -B - "$base" "$lib" <<'PYZIP'
import shutil
import sys
import zipfile
base, lib = sys.argv[1:]
with zipfile.ZipFile(base) as src, zipfile.ZipFile("delta.apk", "x", compresslevel=1) as dest:
    for info in src.infolist():
        # Recreate the archive from its central directory, excluding signing
        # metadata outside the ZIP entries. Preserve each entry's compression method.
        with (open(lib, "rb") if info.filename == lib else src.open(info)) as reader:
            item = zipfile.ZipInfo(info.filename, info.date_time)
            item.compress_type = info.compress_type
            item.external_attr = info.external_attr
            if info.file_size > 8 * 1024 * 1024 and info.compress_type == zipfile.ZIP_DEFLATED:
                dest.writestr(item, reader.read(), compresslevel=0)
            else:
                with dest.open(item, "w") as writer:
                    shutil.copyfileobj(reader, writer, 1024 * 1024)
PYZIP
"$tools/zipalign" -P 16 4 delta.apk aligned.apk
"$tools/apksigner" sign --ks "$HOME/.android/debug.keystore" --ks-pass pass:android \
    --v1-signing-enabled false --v4-signing-enabled false --out control.apk aligned.apk
[[ $(signer control.apk) == "$cert" ]]
"$tools/zipalign" -c -P 16 4 control.apk
python3 -B - "$base" "$candidate" "$lib" <<'PY'
from hashlib import sha256
import sys
import zipfile
def digest(archive, name):
    with archive.open(name) as src:
        h = sha256()
        while block := src.read(1024 * 1024):
            h.update(block)
        return h.digest()
base, candidate, lib = sys.argv[1:]
with zipfile.ZipFile(base) as a, zipfile.ZipFile("control.apk") as b, zipfile.ZipFile(candidate) as c:
    names = set(a.namelist())
    if len(a.namelist()) != len(names) or len(b.namelist()) != len(names) or set(b.namelist()) != names:
        sys.exit("APK entry list changed")
    changed = [n for n in names if digest(a, n) != digest(b, n)]
    if changed != [lib] or digest(c, lib) != digest(b, lib):
        sys.exit("Unexpected APK payload difference")
    print(f"Verified {len(names)} APK entries. Only {lib} changed.")
PY
sha256sum control.apk
