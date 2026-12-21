#!/usr/bin/env python3
"""Compare local APK public signing certificates, DEX markers and packaged native libraries."""

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile

PROJECT = Path(__file__).resolve().parents[2]
OUTPUT = Path("app/build/outputs/apk/debug/app-debug.apk")
KEY_LIBRARIES = {"libwinlator.so", "libxr.so", "libmap_merge_shim.so", "libevshim.so"}
NEW_MARKER = b"WxrPresentStats"
OLD_MARKER = b"StratosPresent"


def build_tools(sdk):
    installed = sdk / "build-tools"
    versions = [p for p in installed.iterdir() if re.fullmatch(r"\d+\.\d+\.\d+", p.name)
                and all((p / tool).is_file() for tool in ("aapt", "apksigner"))]
    if not versions:
        raise ValueError(f"No aapt/apksigner in {installed}")
    return max(versions, key=lambda p: tuple(map(int, p.name.split("."))))


def tool_output(tool, *args):
    return subprocess.run([str(tool), *map(str, args)], stdout=subprocess.PIPE,
                          text=True, check=True).stdout


def inspect(apk, tools):
    metadata = tool_output(tools / "aapt", "dump", "badging", apk)
    package = re.search(r"^package: name='([^']+)' versionCode='([^']+)' versionName='([^']+)'", metadata, re.M)
    if not package:
        raise ValueError(f"No package identity found in {apk}")
    signing = tool_output(tools / "apksigner", "verify", "--print-certs", apk)
    certs = re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-f]{64})$", signing, re.M)
    if not certs:
        raise ValueError(f"No verified signing certificate found in {apk}")

    with ZipFile(apk) as archive:
        libraries = {}
        markers = [False, False]
        for entry in archive.namelist():
            if re.fullmatch(r"classes\d*\.dex", entry):
                dex = archive.read(entry)
                markers[0] |= NEW_MARKER in dex
                markers[1] |= OLD_MARKER in dex
            elif entry.startswith("lib/") and not entry.endswith("/"):
                if entry in libraries:
                    raise ValueError(f"Duplicate library {entry}")
                with archive.open(entry) as stream:
                    libraries[entry] = hashlib.file_digest(stream, "sha256").hexdigest()
        assets = ("AndroidManifest.xml", "assets/imagefs.tzst", "assets/contents/proton-11.0-2-arm64ec-wxr-vr.wcp")
        asset_ids = []
        for entry in assets:
            info = archive.getinfo(entry)
            asset_ids.append((info.file_size, info.CRC))
    return package.groups(), sorted(certs), tuple(markers), libraries, asset_ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=PROJECT / "build/android-sdk")
    for flag, directory in (("default", "wxr"), ("observe", "wxr-observe"), ("legacy", "wxr-present")):
        parser.add_argument(f"--{flag}", type=Path, default=PROJECT / "build" / directory / OUTPUT)
    args = parser.parse_args()
    tools = build_tools(args.sdk)
    baseline = inspect(args.default, tools)
    candidate = inspect(args.observe, tools)
    legacy = inspect(args.legacy, tools)
    status = 0

    for label, artifact, expected in (("default", baseline, (False, False)),
                                      ("observe", candidate, (True, False)),
                                      ("legacy", legacy, (False, True))):
        identity, certs, markers, _, _ = artifact
        print(label, *identity, "cert_sha256=" + ",".join(certs),
              f"observe={int(markers[0])} legacy={int(markers[1])}")
        if artifact[:2] != baseline[:2] or markers != expected:
            status = 1
            print(f"{label}: unexpected APK identity, verified certificate or DEX markers")
    if candidate[4] != baseline[4]:
        status = 1
        print("observe: AndroidManifest.xml or packaged runtime assets differ from the default")
    libraries = set(baseline[3]) | set(candidate[3]) | set(legacy[3])
    if not all(f"lib/arm64-v8a/{name}" in candidate[3] for name in KEY_LIBRARIES):
        status = 1
        print("observe: a required ARM64 native library is missing")
    for label, artifact in (("observe", candidate), ("legacy", legacy)):
        different = [name for name in sorted(libraries) if baseline[3].get(name) != artifact[3].get(name)]
        print(f"{label}: {len(different)} packaged native differences against default ({len(libraries)} paths)")
        for name in different:
            print(name, "default=" + baseline[3].get(name, "missing"), label + "=" + artifact[3].get(name, "missing"))
        if label == "observe" and different:
            status = 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
