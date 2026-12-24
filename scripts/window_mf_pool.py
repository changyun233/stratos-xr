#!/usr/bin/env python3
"""Reversible Wine media-source PE comparison in the idle test prefix only."""
import argparse
import os
from pathlib import Path
import subprocess

if __package__:
    from . import window_fex as fex
else:
    import window_fex as fex

PE = "winegstreamer.dll"
STOCK = "d77963712bb3ef8d924a28a9418b3a0ae558c05e5e31c2ca4904730a0906c5a6"
UNIX = "1f16aa3cbabedc84ed312190566132ed84fac85a3fcb2aa3bdf7a8b4ecee29fb"
EXPECTED = "204188b7a0c41dd97e5fcb299170cf8c4351955bba9c0e8680a20a6406ff3cf8"
TARGET = fex.DRIVE + "/windows/system32/" + PE
BACKUPS = fex.HOME + "/.window-1080"
FLAG = b"STRATOS_MF_POOL"
MODULE = "stratosmfpool"
PAIR = BACKUPS + "/mf-" + EXPECTED[:16]
LIB = "files/contents/Proton/11.0-2-arm64ec-7/lib/wine/aarch64-unix/winegstreamer.so"
GUARD = f"""
for d in {fex.HOME}/.wine {fex.DRIVE} {fex.DRIVE}/windows {fex.DRIVE}/windows/system32 {BACKUPS}; do
    test -d "$d" && test ! -L "$d" || exit 1
done
digest() {{ sha256sum "$1" | cut -c1-64; }}
test "$(digest files/contents/Proton/11.0-2-arm64ec-7/lib/wine/aarch64-unix/winegstreamer.so)" = {UNIX}
t={TARGET}
b={BACKUPS}/winegstreamer.stock.{STOCK}
test -f "$t" && test ! -L "$t" && test ! -L "$b" || exit 1
before=$(digest "$t")
"""


def artifact():
    selected = os.environ.get("STRATOS_MF_POOL_ARTIFACT")
    path = Path(selected) if selected else fex.ROOT / "build/mf-pool-current" / (MODULE + ".dll")
    data = path.read_bytes()
    if (fex.sha(data) != EXPECTED or data[:2] != b"MZ" or
            data[64:81] != b"Wine builtin DLL\0" or
            (FLAG.decode() + "\0").encode("utf-16-le") not in data or
            data.count(MODULE.encode() + b".dll\0") != 2 or b"stratos-mf-pool v=1 " not in data):
        raise ValueError("Unexpected Wine media library")
    return data


def activate(entry):
    """Require both the dedicated binary and an isolated fresh launch."""
    rows = [row for row in entry.splitlines() if row.lstrip().startswith(b"envVars=")]
    if (len(rows) != 1 or not rows[0].startswith(b"envVars=") or FLAG in entry or
            b"stratosWindow=1" not in entry.splitlines() or b"mapMergeShim=1" not in entry.splitlines()):
        raise ValueError("Unexpected or conflicting media profile")
    if b"WINEDLLPATH" in entry:
        raise ValueError("Existing DLL path")
    base = fex.private(GUARD + f"""
test "$before" = {EXPECTED}
test -f "$b" && test "$(digest "$b")" = {STOCK} || exit 1
test "$(digest {PAIR}/aarch64-windows/{MODULE}.dll)" = {EXPECTED}
test "$(digest {PAIR}/aarch64-unix/{MODULE}.so)" = {UNIX}
cd {PAIR}
pwd
""").strip()
    if base not in {prefix + PAIR.encode() for prefix in (b"/data/user/0/com.winlator.cmod/", b"/data/data/com.winlator.cmod/")}:
        raise ValueError("Unexpected DLL path")
    return entry.replace(rows[0], rows[0] + b" " + FLAG + b"=1 WINEDLLPATH=" + base, 1)


def switch(install):
    # Restore from the verified private backup even if the local trial build is gone.
    payload = artifact() if install else None
    if install:
        fex.private(GUARD + f"""
for d in {PAIR} {PAIR}/aarch64-windows {PAIR}/aarch64-unix; do
    test ! -L "$d"
    if test ! -e "$d"; then mkdir "$d"; fi
    test -d "$d"
done
dst={PAIR}/aarch64-unix/{MODULE}.so
test ! -L "$dst"
if test ! -e "$dst"; then cp -p {LIB} "$dst"; fi
test "$(digest "$dst")" = {UNIX}
""")
        fex.stage(f"{PAIR}/aarch64-windows/{MODULE}.dll", payload)
    expected = EXPECTED if install else STOCK
    source = 'cat > "$tmp"' if install else 'cat "$b" > "$tmp"'
    fex.private(GUARD + f"""
case "$before" in {STOCK}|{EXPECTED}) ;; *) exit 1 ;; esac
if test ! -e "$b"; then
    test "$before" = {STOCK}
    stage=$(mktemp {BACKUPS}/mf-stock.XXXXXX)
    cp -p "$t" "$stage"
    test "$(digest "$stage")" = {STOCK}
    mv -n "$stage" "$b"
fi
test -f "$b" && test "$(digest "$b")" = {STOCK} || exit 1
tmp=$(mktemp "$t.pool.XXXXXX")
{source}
chmod 600 "$tmp"
test "$(digest "$tmp")" = {expected}
test -z "$(pidof wineserver || true)"
test ! -L "$t" && test "$(digest "$t")" = "$before" || exit 1
mv -f "$tmp" "$t"
test "$(digest "$t")" = {expected}
""", payload)
    print("Verified", PE, expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "restore"))
    if not os.environ.get("ANDROID_SERIAL"):
        parser.error("Select a single ANDROID_SERIAL")
    try:
        switch(parser.parse_args().action == "install")
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Media profile error: {exc}\n")
