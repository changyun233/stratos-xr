#!/usr/bin/env python3
"""Build and activate libstratos_vfs_cache.so for read-only MSFS package lookups."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "tools/android/vfs-dir-cache.c"
OUT = ROOT / "build/vfs-cache"
SO = OUT / "libstratos_vfs_cache.so"
FLAG = b"STRATOS_VFS_CACHE"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build() -> Path:
    ndk = Path(os.environ.get("ANDROID_NDK_HOME", ROOT / "build/android-sdk/ndk/27.0.12077973"))
    cc = ndk / "toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
    if not cc.is_file():
        raise FileNotFoundError(f"Missing NDK compiler: {cc}")
    OUT.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(cc), "-std=c11", "-O2", "-fPIC", "-shared",
        "-Wall", "-Wextra", "-Werror",
        "-Wl,-z,relro,-z,now,-z,max-page-size=16384",
        "-Wl,-soname,libstratos_vfs_cache.so",
        f"-Wl,--version-script={SRC.with_suffix('.map')}",
        str(SRC), "-ldl",
        "-o", str(SO),
    ]
    subprocess.run(cmd, check=True)
    digest = sha256_file(SO)
    (OUT / "sha256.txt").write_text(f"{digest}  {SO.name}\n")
    print(f"{digest}  {SO}")
    return SO


def activate(entry: bytes, remote_so_path: str) -> bytes:
    """Append STRATOS_VFS_CACHE=1 and LD_PRELOAD entry to a desktop shortcut."""
    if not remote_so_path.startswith("/") or any(c.isspace() for c in remote_so_path):
        raise ValueError("Invalid remote library path")
    rows = [row for row in entry.splitlines() if row.lstrip().startswith(b"envVars=")]
    if len(rows) != 1 or not rows[0].startswith(b"envVars=") or FLAG in entry:
        raise ValueError("Unexpected or conflicting VFS cache shortcut")
    if b"stratosWindow=1" not in entry.splitlines() or b"mapMergeShim=1" not in entry.splitlines():
        raise ValueError("VFS cache requires stratosWindow=1 and mapMergeShim=1")
    row = rows[0]
    parts = row[len(b"envVars="):].split()
    new_parts = []
    saw_preload = False
    for part in parts:
        if part.startswith(b"LD_PRELOAD="):
            saw_preload = True
            existing = part[len(b"LD_PRELOAD="):]
            if remote_so_path.encode() not in existing.split(b":"):
                part = b"LD_PRELOAD=" + existing + b":" + remote_so_path.encode()
        new_parts.append(part)
    if not saw_preload:
        new_parts.append(b"LD_PRELOAD=" + remote_so_path.encode())
    new_parts.append(FLAG + b"=1")
    new_row = b"envVars=" + b" ".join(new_parts)
    return entry.replace(row, new_row, 1)


def install() -> str:
    """Stage the built library on the device (private app dir) and return its absolute path."""
    if not SO.is_file():
        raise FileNotFoundError(f"Missing {SO}; run build first")
    if __package__:
        from . import window_1080 as w
    else:
        import window_1080 as w
    path = w.remote_library("libstratos_vfs_cache.so", SO.read_bytes())
    print(path, sha256_file(SO))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "sha256", "install"))
    args = parser.parse_args()
    if args.action == "build":
        build()
    elif args.action == "install":
        if not os.environ.get("ANDROID_SERIAL"):
            parser.error("Select a single ANDROID_SERIAL")
        install()
    else:
        if not SO.is_file():
            sys.exit(f"Missing {SO}; run build first")
        print(sha256_file(SO))


if __name__ == "__main__":
    main()
