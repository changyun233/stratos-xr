#!/usr/bin/env python3
"""Opt-in file pages for an existing isolated window experiment. Does not launch Steam."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

APP = "com.winlator.cmod"
ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "build/pages/libstratos_pages.so"
HOME = "files/imagefs/home/xuser-4"
DRIVE = HOME + "/.wine/drive_c"
SHORTCUT = DRIVE + "/users/xuser/Desktop/StratosUITest.desktop"
PAGES = DRIVE + "/stratos-xr/pe-pages"
CHECK = f"""
set -eu
umask 077
test -f {HOME}/.stratos-ui-test && test ! -L {HOME} || exit 1
test -s {DRIVE}/stratos-xr/MSFS2024.build
test -s {SHORTCUT} && test ! -L {SHORTCUT} || exit 1
test ! -L {DRIVE}/stratos-xr && test ! -L {PAGES} || exit 1
"""
IDLE = """
if ps -A -o NAME | grep -Eiq 'StratosUI.*steam(webhelper)?[.]exe|FlightSimulator2024[.]exe|StratosUITest[.]exe'; then
    echo 'Close the isolated test client before changing its profile.' >&2
    exit 1
fi
"""


def build():
    sdk = ROOT / "build/android-sdk"
    if not (sdk / "ndk/27.0.12077973").is_dir():
        sdk = Path(os.environ.get("ANDROID_HOME", sdk))
    ndk = Path(os.environ.get("ANDROID_NDK_HOME", sdk / "ndk/27.0.12077973"))
    cc = ndk / "toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
    LIB.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
                    "-Wl,-z,now,-z,relro,-z,defs", ROOT / "tools/android/pe-pages.c",
                    "-o", LIB, "-ldl"], check=True)


def profile(data, appdir, libdir, enable):
    """Keep unrelated environment fields byte-for-byte, never replace foreign preloads."""
    lines = data.splitlines(keepends=True)
    if (b"stratosWindow=1" not in data.splitlines() or b"mapMergeShim=1" not in data.splitlines()
            or not any(s.startswith(b"Exec=") and b"StratosUITest.exe" in s for s in lines)):
        raise ValueError("Expected a windowed test shortcut with map merging")
    if not re.fullmatch(r"/data/(?:user/\d+|data)/com[.]winlator[.]cmod", appdir):
        raise ValueError("Unexpected private data path")
    if not re.fullmatch(r"/data/app/[\w.~=+/-]+/lib/arm64", libdir) or ".." in libdir:
        raise ValueError("Unexpected Android native library path")
    rows = [i for i, line in enumerate(lines) if line.startswith(b"envVars=")]
    if len(rows) != 1:
        raise ValueError("Expected one shortcut environment")
    i = rows[0]
    env = lines[i][8:].rstrip(b"\r\n")
    fields = env.split(b" ")
    image = appdir + "/files/imagefs/usr/lib"
    pages = appdir + "/" + PAGES
    first = f"LD_PRELOAD={image}/libandroid-sysvshm.so:{image}/libevshim.so:".encode()
    last = f"/libmap_merge_shim.so:{pages}/{LIB.name}".encode()
    cache = f"STRATOS_PAGE_DIR={pages}".encode()
    other = [x for x in fields if x.startswith((b"LD_PRELOAD=", b"STRATOS_PAGE_DIR="))]
    if other:
        # Accept only our exact list, including a former APK's install path.
        if (len(other) != 2 or other[1] != cache or not other[0].startswith(first)
                or not other[0].endswith(last)
                or not re.fullmatch(rb"/data/app/[\w.~=+/-]+/lib/arm64", other[0][len(first):-len(last)])):
            raise ValueError("Existing preload is not managed by this tool")
        fields = [x for x in fields if x not in other]
    if enable:
        fields += [first + libdir.encode() + last, cache]
    lines[i] = b"envVars=" + b" ".join(fields) + lines[i][8+len(env):]
    return b"".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "enable", "disable"))
    args = parser.parse_args()
    if args.action != "disable":
        build()
    if args.action == "build":
        print(LIB)
        return

    def private(cmd, data=None):
        return subprocess.check_output(["adb", "shell", "-T", shlex.join(
            ["run-as", APP, "sh", "-ec", CHECK + IDLE + cmd])], input=data)

    apk = subprocess.check_output(["adb", "shell", "-T", "pm", "path", APP], text=True)
    native = str(Path(apk.splitlines()[0].removeprefix("package:")).parent / "lib/arm64")
    appdir = private("pwd").decode().strip()
    old = private("cat " + SHORTCUT)
    new = profile(old, appdir, native, args.action == "enable")
    if args.action == "enable":
        binary = LIB.read_bytes()
        private(f"""
test -r {shlex.quote(native + '/libmap_merge_shim.so')}
test -s {DRIVE}/StratosUI/bin/cef/cef.win64/libcef.dll
mkdir -p {PAGES}
chmod 700 {PAGES}
f=$(mktemp {PAGES}/lib.XXXXXX)
cat > "$f"
test "$(sha256sum "$f" | cut -d' ' -f1)" = {hashlib.sha256(binary).hexdigest()}
mv -f "$f" {PAGES}/{LIB.name}
""", binary)
    if old != new:
        private(f"""
f={SHORTCUT}
b=$(mktemp -d {HOME}/.window-pages.XXXXXX)
cp "$f" "$b/saved.desktop"
cat > "$b/new"
test "$(sha256sum "$f" | cut -d' ' -f1)" = {hashlib.sha256(old).hexdigest()}
mv "$b/new" "$f"
""", new)
    if private("cat " + SHORTCUT) != new:
        raise ValueError("Shortcut changed during deployment")
    print("Window page sharing " + args.action + "d. Existing cache files retained.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
