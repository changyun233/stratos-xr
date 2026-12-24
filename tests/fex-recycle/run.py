"""Compile the real lookup cache on Linux and compare named arena RSS."""
import csv
import json
from pathlib import Path
import shlex
from statistics import median
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def compile_test(tree, dest, sanitize):
    commands = json.loads((tree / "fexbuild/compile_commands.json").read_text())
    command = next(row["command"] for row in commands if row["file"].endswith("/LookupCache.cpp"))
    includes = [arg for arg in shlex.split(command) if arg.startswith("-I")]
    src = tree / "fex-src"
    core = src / "FEXCore/Source"
    flags = ["-std=gnu++20", "-O2", "-DARCHITECTURE_x86_64=1", "-DFEXCORE_HAS_PRESERVE_ALL_ATTR=0",
             "-DFEXCORE_PRESERVE_ALL_ATTR=", "-DJIT_ARM64", "-mcx16", "-fno-exceptions",
             "-fno-strict-aliasing", "-ffunction-sections", "-fdata-sections",
             "-Wno-deprecated-enum-enum-conversion"]
    if sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-DASSERTIONS_ENABLED=1"]
    sources = [core / "Interface/Core/LookupCache.cpp", src / "External/fmt/src/format.cc",
               Path(__file__).with_name("links.cpp")]
    sources.extend(core / "Utils" / (name + ".cpp")
                   for name in ("Allocator", "AllocatorHooks", "LogManager", "ForcedAssert"))
    subprocess.run(["clang++", *flags, *includes, *sources, "-Wl,--gc-sections", "-o", dest], check=True)
    subprocess.run([dest], check=True)


def run():
    with tempfile.TemporaryDirectory() as directory:
        for mode in ("oryon-10x", "oryon-recycle"):
            tree = ROOT / "build" / (mode + "-current")
            exe = Path(directory) / mode
            compile_test(tree, exe, False)
            for case in ("erase", "clear"):
                data = subprocess.check_output([exe, "32", "120000", case], text=True)
                rows = list(csv.DictReader(data.splitlines()))
                first, last = rows[0], rows[-1]
                per_batch = [int(row["fill_cpu_ns"]) + int(row["reset_cpu_ns"]) for row in rows]
                print(mode, case, "final RSS KiB", last["arena_post_rss_kib"],
                      "median fill + reset ms", round(median(per_batch) / 1e6, 3),
                      "median reset ms", round(median(int(r["reset_cpu_ns"]) for r in rows) / 1e6, 4),
                      flush=True)
                if mode == "oryon-recycle":
                    if int(last["arena_post_size_kib"]) > int(first["arena_pre_size_kib"]):
                        raise RuntimeError("Registry grew across identical batches")
                    if case == "clear" and int(last["arena_post_size_kib"]) > 4:
                        raise RuntimeError("Full clear retained more than one page")
        compile_test(tree, exe, True)
        for case in ("erase", "clear"):
            subprocess.run([exe, "4", "10000", case], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    run()
