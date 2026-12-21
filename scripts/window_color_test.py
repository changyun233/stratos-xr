#!/usr/bin/env python3
"""Test only raw GStreamer video frames in the idle private Android prefix."""
import argparse
import re
import subprocess

if __package__:
    from .window_fex import BASE, ROOT, private, sha, stage
else:
    from window_fex import BASE, ROOT, private, sha, stage


FILTER = "libgstvideoconvertscale.so"
EXPECTED = {
    "check": "7301cd4a1f1c4e0463b31292635cf8bdf6e6625982f891e9ccf91408068e26a1",
    "auto": "3cedef072c42a06455839ec8ae951a9f3506fa8e420cc08ab290c057633ddd31",
    "serial": "936a5b30d6f02311f2268c93a7b4941d2360b4d9ead5f5f4af9fc1a7178fdae1",
}
GSTVIDEO = "f533625da2962f8231248b4da15ba70fb6274de45d6d79053456119a4036a239"


def probe(mode, frames):
    if mode not in ("auto", "serial") or type(frames) is not int or not 1 <= frames <= 100:
        raise ValueError("Select auto or serial and 1 to 100 synthetic frames")
    base = ROOT / "build/color-filter"
    files = {"check": (base / "check").read_bytes(), mode: (base / mode / FILTER).read_bytes()}
    for name, data in files.items():
        if sha(data) != EXPECTED[name]:
            raise ValueError("Unexpected local build for " + name)
    work = private(f"mktemp -d {BASE}/rawcolor.XXXXXX").decode().strip()
    if not re.fullmatch(re.escape(BASE) + r"/rawcolor[.][A-Za-z0-9]{6}", work):
        raise ValueError("Unexpected temporary path")
    print(work, mode, frames, flush=True)
    stage(work + "/check", files["check"])
    stage(work + "/" + FILTER, files[mode])
    # Use the container driver only in this short-lived probe process.
    output = private(f"""
imagefs=$PWD/files/imagefs
test "$(sha256sum "$imagefs/usr/lib/libgstvideo-1.0.so.0.2601.0" | cut -d' ' -f1)" = {GSTVIDEO}
test ! -L {work}
cd {work}
test -f check && test ! -L check && test ! -L {FILTER} || exit 1
test "$(sha256sum check | cut -d' ' -f1)" = {EXPECTED['check']}
test "$(sha256sum {FILTER} | cut -d' ' -f1)" = {EXPECTED[mode]}
chmod 700 check
export ADRENOTOOLS_HOOKS_PATH="$imagefs/usr/lib"
export ADRENOTOOLS_DRIVER_PATH="$imagefs/contents/adrenotools/adrenotools-Turnip_Gen8_V37/"
test -f "$ADRENOTOOLS_DRIVER_PATH/libvulkan_freedreno.so"
export ADRENOTOOLS_DRIVER_NAME=libvulkan_freedreno.so WRAPPER_EXTENSION_BLACKLIST="" TU_DEBUG=noconform
export VK_LAYER_PATH="$imagefs/usr/share/vulkan/implicit_layer.d:$imagefs/usr/share/vulkan/explicit_layer.d"
export VK_ICD_FILENAMES="$imagefs/usr/share/vulkan/icd.d/wrapper_icd.aarch64.json"
export WRAPPER_DISABLE_PRESENT_WAIT=1 HOME="$imagefs/home/xuser-4" PREFIX="$imagefs/usr" TMPDIR="$imagefs/usr/tmp"
LD_PRELOAD= LD_LIBRARY_PATH="$imagefs/usr/lib:/system/lib64" ./check "$PWD/{FILTER}" {frames} {int(mode == 'serial')}
""")
    print(output.decode(), end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("auto", "serial"))
    parser.add_argument("frames", nargs="?", type=int, default=10)
    args = parser.parse_args()
    try:
        probe(args.mode, args.frames)
    except subprocess.CalledProcessError as error:
        if error.output:
            print(error.output.decode(errors="replace"))
        parser.exit(1, "Device raw filter check failed\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Filter check failed: {error}\n")
