"""Opt-in V41 driver for this shortcut only. Don't replace the project's V37."""
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

V41 = "stratos-Turnip_Gen8_V41"
ARCHIVE = Path(__file__).resolve().parents[1] / "build/video/turnip/Turnip_Gen8_V41.zip"
URL = "https://github.com/StevenMXZ/Adreno-Tools-Drivers/releases/download/v27-r4/Turnip_Gen8_V41.zip"
DIGEST = "7de273e2f306beaa3134d64e922f15ddd0a4a841a062e81b1d8a4877b4ae6906"
V37_FILES = {
    "meta.json": "17be1f7b2875f5c3ac7b32f58eaf6ad2bb3bc0bb43001e5e0ce2f2946d500793",
    "libvulkan_freedreno.so": "b6d445f512d15bb94be3d46bb2e2d27f604f161bf7400f32ed6008de59844c7f",
}


def add_driver_options(parser):
    variants = parser.add_mutually_exclusive_group()
    for variant in ("standard", "patched"):
        flag = "--turnip-v41" if variant == "standard" else "--turnip-v41-patched"
        variants.add_argument(flag, dest="turnip_v41", action="store_const", const=variant,
                              help=f"Test V41 {variant} on this shortcut, keep V37 as default")


def select_v41(p, desktop, variant="standard"):
    """Only use the two verified assets from the pinned AdrenoTools archive."""
    if variant == "standard":
        path, url, digest, directory = ARCHIVE, URL, DIGEST, V41
    elif variant == "patched":
        path = ARCHIVE.with_name("Turnip_Gen8_V41_patched.zip")
        url = URL.rsplit("/", 1)[0] + "/" + path.name
        digest = "aa9a0bef9138a30a81b0036ee661e8878e463e14cf5aa8db72bc066ea35e55e2"
        directory = V41 + "_patched"
    else:
        raise ValueError("Unknown Turnip V41 variant")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        subprocess.run(["curl", "-fsSL", "--retry", "2", "--proto", "=https", "--proto-redir",
                        "=https", "-o", str(tmp), url], check=True)
        if hashlib.sha256(tmp.read_bytes()).hexdigest() != digest:
            raise ValueError("Unexpected Turnip V41 download")
        tmp.replace(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Unexpected Turnip V41 archive")
    with zipfile.ZipFile(path) as archive:
        data = {name: archive.read(name) for name in V37_FILES}
    if json.loads(data["meta.json"])["libraryName"] != "libvulkan_freedreno.so":
        raise ValueError("Unexpected driver manifest")

    root = "files/imagefs/contents/adrenotools"
    base = root + "/adrenotools-Turnip_Gen8_V37"
    backup = p.home + "/.stratos-arm64ec/turnip-v37"
    dest = root + "/" + directory
    p.private(f"mkdir -p {backup}")
    for name, sha in V37_FILES.items():
        p.private(f"test -f {backup}/{name} || cp -p {base}/{name} {backup}/{name}")
        for folder in (base, backup):
            if p.private(f"sha256sum {folder}/{name}").split()[0] != sha:
                raise ValueError("Unexpected V37 driver or backup")
    if not p.private(f"if test -d {dest}; then echo yes; fi"):
        p.private(f"mkdir -p {dest}.partial")
        for name, content in data.items():
            p.put(f"{dest}.partial/{name}", content)
        p.private(f"chmod 700 {dest}.partial/libvulkan_freedreno.so && test ! -e {dest} && "
                  f"mv -T {dest}.partial {dest}")
    for name, content in data.items():
        if p.private(f"sha256sum {dest}/{name}").split()[0] != hashlib.sha256(content).hexdigest():
            raise ValueError("Unexpected V41 driver in application storage")
    print(f"Shortcut driver override: Turnip Gen8 V41 {variant}. V37 is unchanged.", flush=True)
    return desktop + f"wrapperGraphicsDriverVersion={directory}\n".encode()
