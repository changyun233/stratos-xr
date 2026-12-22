#!/usr/bin/env python3
"""Build the probe-only FEXCore comparison without linking ARM64EC ThinLTO objects directly."""
import argparse
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from . import window_fex as fex
else:
    import window_fex as fex

CORE_OBJECT_DIR = "FEXCore/Source/CMakeFiles/FEXCore_object.dir/"
NATIVE_LONG_JUMP = CORE_OBJECT_DIR + "Utils/LongJump.cpp.obj"
BUILTIN = b"Wine builtin DLL\0"
REVISION = "14c92681f4d62cf84d901460e0358de09c8847a7"


def native_link(command, native_build, compiler):
    # CMake's response is a command list. Keep only the single native compiler
    # invocation. The trailing CMake post-link command targets the lifetime DLL.
    words = shlex.split(command)
    if words[:3] != [":", "&&", str(compiler)] or "&&" not in words[3:]:
        raise ValueError("Unexpected lifetime ARM64EC link recipe")
    args = words[2:words.index("&&", 3)]
    if args.count("-o") != 1 or args[args.index("-o") + 1] != str(fex.BINARY.relative_to("fexbuild")):
        raise ValueError("Expected the lifetime build link target")
    if any(arg.startswith(("-flto", "@")) for arg in args):
        raise ValueError("Expected a native lifetime link recipe")

    objects = [arg for arg in args if arg.startswith(CORE_OBJECT_DIR) and arg.endswith(".obj")]
    if len(set(objects)) != 58 or len(objects) != 58 or NATIVE_LONG_JUMP not in objects:
        raise ValueError("Unexpected FEXCore object manifest")
    bitcode = [arg for arg in objects if arg != NATIVE_LONG_JUMP]
    selected = set(bitcode)
    for arg in args:
        if arg not in selected and arg.endswith((".obj", ".a", ".def")) and not arg.startswith("-"):
            path = native_build / arg
            if not path.is_file():
                raise ValueError(f"Missing native link input: {path.name}")
    return args, bitcode


def output_link(args, bitcode, native_build, out):
    merged = out / "core.obj"
    dll = out / fex.BINARY
    imports = dll.with_suffix(".dll.a")
    args = args.copy()
    args[args.index("-o") + 1] = str(dll)
    args[args.index(bitcode[0])] = str(merged)
    return [
        str(native_build / arg) if not arg.startswith("-") and arg.endswith((".obj", ".a", ".def")) else arg
        for arg in args if arg not in bitcode and not arg.startswith("-Wl,--out-implib,")
    ] + ["-Wl,--no-insert-timestamp", "-Wl,--out-implib," + str(imports)]


def pe_interface(image, toolchain, out, env):
    result = subprocess.check_output([str(toolchain / "llvm-readobj"), "--file-headers", "--coff-imports",
                                      "--coff-exports", str(image)], cwd=out, env=env, text=True)
    keys = ("Format:", "Arch:", "AddressSize:", "Machine:", "FileAlignment:", "SectionAlignment:", "Magic:",
            "Subsystem:", "SizeOfStackReserve:", "SizeOfStackCommit:", "SizeOfHeapReserve:", "SizeOfHeapCommit:",
            "Name:", "Symbol:", "Ordinal:")
    selected = tuple(line.strip() for line in result.splitlines() if line.strip().startswith(keys))
    if not {"Machine: IMAGE_FILE_MACHINE_ARM64EC (0xA641)", "FileAlignment: 4096", "SectionAlignment: 4096"} <= set(selected):
        raise ValueError("Unexpected ARM64EC PE format or alignment")
    return selected, result


def build(jobs):
    root = fex.ROOT
    build_root = root / "build"
    baseline = (build_root / "fibers" / fex.LIFETIME_BUILD).resolve()
    native_build = baseline / "fexbuild"
    original = baseline / fex.BINARY
    expected = fex.lifetime_binary("lifetime")
    if build_root.is_symlink() or original.read_bytes() != expected:
        raise ValueError("Expected the prepared lifetime build")

    current = build_root / fex.CORE_LTO_BUILD
    if os.path.lexists(current) and (not current.is_symlink() or
            "/" in os.readlink(current) or not os.readlink(current).startswith("core-lto-")):
        raise ValueError("Unexpected core-lto-current path")

    toolchain = build_root / "fibers" / "toolchain" / "bin"
    compiler = toolchain / "arm64ec-w64-mingw32-clang++"
    out = Path(tempfile.mkdtemp(prefix="core-lto-", dir=build_root))
    print(f"Building in {out}", flush=True)
    env = dict(os.environ, PATH=str(toolchain) + os.pathsep + os.environ["PATH"], TMPDIR=str(out))
    llvm_link = shutil.which("llvm-link", path=env["PATH"])
    if llvm_link is None:
        raise ValueError("Expected host llvm-link on PATH")
    cmd = subprocess.check_output(["ninja", "-t", "commands", "arm64ecfex"],
                                  cwd=native_build, env=env, text=True).splitlines()[-1]
    args, bitcode = native_link(cmd, native_build, compiler)

    source, objects = out / "fex-src", out / "fexbuild"
    shutil.copytree(baseline / "fex-src", source, ignore=shutil.ignore_patterns(".git"), symlinks=True)
    configure = ["cmake", "-G", "Ninja", "-S", str(source), "-B", str(objects),
                 "-DCMAKE_TOOLCHAIN_FILE=" + str(source / "Data/CMake/toolchain_mingw.cmake"),
                 "-DMINGW_TRIPLE=arm64ec-w64-mingw32", "-DCMAKE_BUILD_TYPE=Release", "-DENABLE_LTO=True",
                 "-DBUILD_TESTING=OFF", "-DENABLE_ASSERTIONS=OFF", "-DBUILD_FEXCONFIG=OFF",
                 "-DTUNE_CPU=generic", "-DTUNE_ARCH=generic", "-DOVERRIDE_VERSION=FEX-2610",
                 "-DOVERRIDE_HASH=" + REVISION, "-DCMAKE_SHARED_LINKER_FLAGS=-Wl,--no-insert-timestamp"]
    subprocess.run(configure, cwd=out, env=env, check=True)
    subprocess.run(["ninja", "-j", str(jobs), *bitcode], cwd=objects, env=env, check=True)

    for item in bitcode:
        with (objects / item).open("rb") as handle:
            if handle.read(4) != b"BC\xc0\xde":
                raise ValueError(f"Not LLVM bitcode: {Path(item).name}")
    merged = out / "core.bc"
    subprocess.run([llvm_link, *bitcode, "-o", str(merged)], cwd=objects, env=env, check=True)
    subprocess.run([str(compiler), "-O3", "-fomit-frame-pointer", "-fno-strict-aliasing", "-fno-exceptions",
                    "-march=armv8-a+crc", "-mcpu=generic", "-ffunction-sections", "-fwrapv",
                    "-c", str(merged), "-o", str(out / "core.obj")], cwd=out, env=env, check=True)

    dll = out / fex.BINARY
    dll.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(output_link(args, bitcode, native_build, out), cwd=out, env=env, check=True)
    stamp = (source / "Source/Windows/wine_builtin.bin").read_bytes()[:32]
    if len(stamp) != 32 or not stamp.startswith(BUILTIN):
        raise ValueError("Unexpected Wine builtin stamp")
    with dll.open("r+b") as handle:
        handle.seek(64)
        handle.write(stamp)

    before, _ = pe_interface(original, toolchain, out, env)
    after, report = pe_interface(dll, toolchain, out, env)
    (out / "pe.txt").write_text(report)
    if after != before:
        raise ValueError("Lifetime import/export or PE ABI alignment differs")
    with dll.open("rb") as handle:
        handle.seek(64)
        if handle.read(len(BUILTIN)) != BUILTIN:
            raise ValueError("Missing Wine builtin stamp")
    digest = fex.sha(dll.read_bytes())
    print(f"{digest}  {dll}", flush=True)
    if digest != fex.CORE_LTO_SHA256:
        raise ValueError("Core LTO DLL does not match the fixed probe SHA-256")
    link = out / ".publish"
    link.symlink_to(out.name)
    link.replace(current)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=os.environ.get("JOBS", "8"))
    options = parser.parse_args()
    if options.jobs < 1:
        parser.error("A positive job count is required")
    try:
        build(options.jobs)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
