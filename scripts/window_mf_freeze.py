#!/usr/bin/env python3
"""Reversible Wine media-source 4K boot-freeze PE helper (stratosmffreeze.dll)."""
import argparse
import os
import subprocess

if __package__:
    from . import window_fex as fex
else:
    import window_fex as fex

PE = "winegstreamer.dll"
STOCK = "d77963712bb3ef8d924a28a9418b3a0ae558c05e5e31c2ca4904730a0906c5a6"
UNIX = "1f16aa3cbabedc84ed312190566132ed84fac85a3fcb2aa3bdf7a8b4ecee29fb"
TARGET = fex.DRIVE + "/windows/system32/" + PE
BACKUPS = fex.HOME + "/.window-1080"
FLAG = b"STRATOS_BOOT_VIDEO_FREEZE"
MODULE = "stratosmffreeze"


def expected_sha() -> str:
    sha_file = fex.ROOT / "build/mf-freeze-current/sha256.txt"
    return sha_file.read_text().split()[0]


def artifact():
    expected = expected_sha()
    data = (fex.ROOT / "build/mf-freeze-current" / (MODULE + ".dll")).read_bytes()
    if (fex.sha(data) != expected or data[:2] != b"MZ" or
            data[64:81] != b"Wine builtin DLL\0" or
            (FLAG.decode() + "\0").encode("utf-16-le") not in data or
            (b"STRATOS_MF_POOL\0").decode("ascii").encode("utf-16-le") not in data or
            data.count(MODULE.encode() + b".dll\0") != 2 or
            b"stratos-mf-freeze v=1 " not in data):
        raise ValueError("Unexpected Wine freeze media library")
    return data, expected


def activate(entry: bytes) -> bytes:
    """Require stratosmffreeze pair and enable STRATOS_BOOT_VIDEO_FREEZE=1."""
    rows = [row for row in entry.splitlines() if row.lstrip().startswith(b"envVars=")]
    if (len(rows) != 1 or not rows[0].startswith(b"envVars=") or FLAG in entry or
            b"STRATOS_MF_POOL" in entry or
            b"stratosWindow=1" not in entry.splitlines() or
            b"mapMergeShim=1" not in entry.splitlines()):
        raise ValueError("Unexpected or conflicting media freeze profile")
    if b"WINEDLLPATH" in entry:
        raise ValueError("Existing DLL path")
    expected = expected_sha()
    pair = BACKUPS + "/mf-freeze-" + expected[:16]
    base = fex.private(f"""
digest() {{ sha256sum "$1" | cut -c1-64; }}
test "$(digest {TARGET})" = {expected}
test -f {BACKUPS}/winegstreamer.stock.{STOCK} && test "$(digest {BACKUPS}/winegstreamer.stock.{STOCK})" = {STOCK} || exit 1
test "$(digest {pair}/aarch64-windows/{MODULE}.dll)" = {expected}
test "$(digest {pair}/aarch64-unix/{MODULE}.so)" = {UNIX}
cd {pair}
pwd
""").strip()
    if base not in {prefix + pair.encode() for prefix in (b"/data/user/0/com.winlator.cmod/", b"/data/data/com.winlator.cmod/")}:
        raise ValueError("Unexpected DLL path")
    return entry.replace(
        rows[0],
        rows[0] + b" " + FLAG + b"=1 STRATOS_MF_POOL=1 WINEDLLPATH=" + base,
        1,
    )


def switch(install: bool):
    payload, expected = artifact() if install else (None, STOCK)
    pair = BACKUPS + "/mf-freeze-" + expected[:16]
    if install:
        fex.private(f"""
for d in {pair} {pair}/aarch64-windows {pair}/aarch64-unix; do
    test ! -L "$d"
    if test ! -e "$d"; then mkdir "$d"; fi
    test -d "$d"
done
dst={pair}/aarch64-unix/{MODULE}.so
test ! -L "$dst"
if test ! -e "$dst"; then cp -p files/contents/Proton/11.0-2-arm64ec-7/lib/wine/aarch64-unix/winegstreamer.so "$dst"; fi
test "$(sha256sum "$dst" | cut -c1-64)" = {UNIX}
""")
        fex.stage(f"{pair}/aarch64-windows/{MODULE}.dll", payload)
    source = 'cat > "$tmp"' if install else f'cat "{BACKUPS}/winegstreamer.stock.{STOCK}" > "$tmp"'
    fex.private(f"""
digest() {{ sha256sum "$1" | cut -c1-64; }}
t={TARGET}
b={BACKUPS}/winegstreamer.stock.{STOCK}
test -f "$t" && test ! -L "$t" && test ! -L "$b" || exit 1
before=$(digest "$t")
if test ! -e "$b"; then
    test "$before" = {STOCK}
    stage=$(mktemp {BACKUPS}/mf-stock.XXXXXX)
    cp -p "$t" "$stage"
    test "$(digest "$stage")" = {STOCK}
    mv -n "$stage" "$b"
fi
test -f "$b" && test "$(digest "$b")" = {STOCK} || exit 1
tmp=$(mktemp "$t.freeze.XXXXXX")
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
        parser.exit(1, f"Media freeze profile error: {exc}\n")
