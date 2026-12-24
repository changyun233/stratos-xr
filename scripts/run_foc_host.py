#!/usr/bin/env python3
"""Run the FOC fixture against an isolated, locally built Wine runtime."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

CACHE_NAME = re.compile(r"focprobe\.exe-[0-9a-f]{16}-[0-9a-f]{16}")
WINEBOOT = r"C:\windows\system32\wineboot.exe"
PROBE = r"C:\foc\focprobe.exe"
COMPILER = r"C:\foc\FEXOfflineCompiler64.exe"


class HostTransport:
    def __init__(self, wine_dir: Path, prefix: Path, runtime_dir: Path, timeout: int):
        self.foc_dir = prefix / "drive_c/foc"
        self.loader = wine_dir / "arm/loader/wine"
        self.server = wine_dir / "arm/server/wineserver"
        self.timeout = timeout
        self.env = {
            "PATH": f"{self.server.parent}:{self.loader.parent}:/usr/bin",
            "XDG_RUNTIME_DIR": str(runtime_dir),
            "USER": "foclab",
            "LC_ALL": "C",
            "WINEPREFIX": str(prefix),
            "WINEARCH": "win64",
            "WINELOADER": str(self.loader),
            "WINESERVER": str(self.server),
            "QEMU_LD_PREFIX": "/usr/aarch64-linux-gnu",
            "QEMU_CPU": "max,sve-max-vq=1",
            "PROTON_NO_NTSYNC": "1",
            "WINEESYNC": "0",
            "WINEFSYNC": "0",
            "WINEDEBUG": "-all,err+module,err+seh",
            "WINEDLLOVERRIDES": "mscoree,mshtml=",
        }

    def _invoke(self, command: list[str | Path], env: dict[str, str],
                stdout=subprocess.PIPE) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                command, env=env, stdin=subprocess.DEVNULL, stdout=stdout,
                stderr=subprocess.STDOUT, timeout=self.timeout, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"could not complete {command[0]}: {exc}") from exc

    def boot(self, log: Path) -> None:
        with log.open("xb") as stream:
            for command in ([self.server, "-p300"], [self.loader, WINEBOOT]):
                result = self._invoke(command, self.env, stdout=stream)
                if result.returncode:
                    raise ValueError(f"{command[0].name} exited {result.returncode}. See {log}")

    def stop(self) -> None:
        try:
            self._invoke([self.server, "-k"], self.env, stdout=subprocess.DEVNULL)
            self._invoke([self.server, "-w"], self.env, stdout=subprocess.DEVNULL)
        except ValueError:
            # The outer sandbox also stops every process in its PID namespace.
            pass

    def put_probe(self, data: bytes) -> None:
        target = self.foc_dir / "focprobe.exe"
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.foc_dir, prefix=".probe-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
            os.replace(temporary, target)
            if hashlib.sha256(target.read_bytes()).digest() != hashlib.sha256(data).digest():
                raise ValueError("staged probe digest differs from the input")
        except OSError as exc:
            raise ValueError(f"could not stage probe: {exc}") from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def run(self, args: list[str], env: dict[str, str]) -> tuple[int, bytes]:
        if not args or args[0].lower() not in (PROBE.lower(), COMPILER.lower()):
            raise ValueError("unexpected FOC executable")
        if (self.env.keys() & env.keys()) - {"WINEDEBUG"}:
            raise ValueError("FOC arguments attempted to override the host runtime")
        result = self._invoke([self.loader, *args], self.env | env)
        return result.returncode, result.stdout

    def read_cache(self, filename: str) -> bytes:
        if not CACHE_NAME.fullmatch(filename):
            raise ValueError(f"invalid FOC cache filename {filename!r}")
        try:
            directory = os.open(self.foc_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                for name in ("data", "cache"):
                    child = os.open(
                        name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory,
                    )
                    os.close(directory)
                    directory = child
                descriptor = os.open(
                    filename, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory,
                )
                with os.fdopen(descriptor, "rb") as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise ValueError("FOC cache entry must be a regular file")
                    return stream.read()
            finally:
                os.close(directory)
        except OSError as exc:
            raise ValueError(f"could not read FOC cache {filename}: {exc}") from exc

    def codemap_snapshot(self) -> bytes:
        directory = self.foc_dir / "data/codemap"
        if directory.is_symlink():
            raise ValueError("FOC code map directory is a symlink")
        entries = []
        for path in sorted(directory.rglob("*.bin")):
            if path.is_symlink() or not path.is_file():
                raise ValueError("FOC code map entry must be a regular file")
            with path.open("rb") as stream:
                checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            entries.append(f"{checksum}  {path.relative_to(directory).as_posix()}\n".encode())
        return b"".join(entries)


    def backup_pending_codemap(self) -> None:
        directory = self.foc_dir / "data/codemap/new"
        pending = list(directory.glob("focprobe.exe-*.bin"))
        if len(pending) != 1 or pending[0].is_symlink() or not pending[0].is_file():
            raise ValueError("Expected one pending self-test CodeMap")
        path, = pending
        self.pending_codemap = path, path.read_bytes()

    def restore_pending_codemap(self) -> None:
        path, data = self.pending_codemap
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(data)
        del self.pending_codemap


def check_incomplete_cache(transport, report, output):
    """Exercise incomplete-file recovery only in the disposable host sandbox."""
    import foc_probe as probe

    cache = report["cache"]
    name = cache["filename"]
    original = transport.read_cache(name)
    path = transport.foc_dir / "data/cache" / name
    if hashlib.sha256(original).hexdigest() != cache["sha256"]:
        raise ValueError("cached output changed before incomplete-file check")

    def replace(data):
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            stream.write(data)
        os.replace(stream.name, path)

    def run(label, mode, *, main=False):
        snapshot = transport.codemap_snapshot() if main else None
        with (output / f"{label}.log").open("xb") as stream:
            settings = probe._MAIN if main else probe._OFFLINE
            status, raw = transport.run([PROBE], {**probe._ENV, **settings})
            stream.write(raw)
        text = raw.decode("utf-8", "replace").replace("\r", "")
        if status or (mode == "jit" and "Failed to load cache: focprobe.exe-" not in text):
            raise ValueError(f"{label}: cache recovery failed")
        info = probe._check_guest(text, label, mode, offline=True, variant=0,
                                  cache_entries=cache["entries"], wide=report["wide"],
                                  large=report.get("large", False), main=main)
        reference = report["stages"]["capture" if mode == "jit" else "replay"]
        if any(info[k] != reference[k] for k in ("module", "config", "rvas", "offline_installed")):
            raise ValueError(f"{label}: unexpected image or coverage")
        if main:
            if transport.codemap_snapshot() != snapshot:
                raise ValueError(f"{label}: main-only recovery changed the code map")
            info["codemap_unchanged"] = True
        report["stages"][label] = {"exit": status, **info}

    try:
        for label, cutoff in (("short-header", 8), ("short-table", len(original) - 1)):
            replace(original[:cutoff])
            run(label, "jit")
            if report["main_replay_supported"]:
                run(f"main-{label}", "jit", main=True)
    finally:
        replace(original)
    run("intact", "offline")
    if report["main_replay_supported"]:
        run("main-intact", "offline", main=True)


def worker(pair_dir: str, wine_dir: str, output_dir: str, state_dir: str, timeout: str, fixture: str) -> int:
    from foc_probe import read_inputs, run_series

    pair, wine, output, state = map(Path, (pair_dir, wine_dir, output_dir, state_dir))
    try:
        payloads, version = read_inputs(
            pair, wide=fixture == "wide", large=fixture == "large", partial=fixture == "partial",
        )
        prefix = state / "prefix"
        shutil.copytree(wine / "prefix", prefix, symlinks=True)
        runtime = state / "runtime"
        runtime.mkdir(mode=0o700)
        transport = HostTransport(wine, prefix, runtime, int(timeout))
        transport.foc_dir.mkdir()
        for folder in ("data", "cfg"):
            (transport.foc_dir / folder).mkdir()
        (prefix / "drive_c/windows/system32/libarm64ecfex.dll").write_bytes(
            payloads["libarm64ecfex.dll"],
        )
        (transport.foc_dir / "FEXOfflineCompiler64.exe").write_bytes(
            payloads["FEXOfflineCompiler64.exe"],
        )

        try:
            transport.boot(state / "wineboot.log")
            if fixture == "partial":
                from foc_partial import run_partial

                report = run_partial(transport, payloads["original"], version, output)
            else:
                report = run_series(transport, payloads, version, output)
                check_incomplete_cache(transport, report, output)
        finally:
            transport.stop()

        with (output / "report.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, sort_keys=True)
            stream.write("\n")
    except (KeyError, OSError, ValueError) as exc:
        print(f"FOC host run failed: {exc}", file=sys.stderr)
        return 1
    return 0


def run_sandbox(pair: Path, wine: Path, output: Path, timeout: int, wide: bool, large=False, partial=False) -> int:
    if any(output.is_relative_to(source) or source.is_relative_to(output) for source in (pair, wine)):
        raise ValueError("output must be separate from the paired payloads and Wine build")
    for source in (pair, wine / "prefix"):
        if not source.is_dir():
            raise ValueError(f"required input directory is missing: {source}")
    for binary in (wine / "arm/loader/wine", wine / "arm/server/wineserver"):
        if not os.access(binary, os.X_OK):
            raise ValueError(f"Wine executable is missing: {binary}")

    output.mkdir(parents=True, exist_ok=True)
    with (output / ".host-run.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("another FOC host run is using this output directory") from exc
        if (output / "report.json").exists():
            raise ValueError("output directory already contains report.json")
        state = Path(tempfile.mkdtemp(prefix="host-", dir=output))
        home = state / "home"
        home.mkdir(mode=0o700)
        passwd, group, machine_id = (state / filename for filename in ("passwd", "group", "machine-id"))
        passwd.write_text(
            f"foclab:x:{os.getuid()}:{os.getgid()}:FOC lab:{home}:/usr/bin/bash\n", encoding="utf-8",
        )
        group.write_text(f"foclab:x:{os.getgid()}:\n", encoding="utf-8")
        machine_id.write_text(f"{os.urandom(16).hex()}\n", encoding="ascii")

        scripts = Path(__file__).resolve().parent
        fixture = "partial" if partial else "large" if large else "wide" if wide else "standard"
        build = scripts.parent / "build"
        fixtures = build / ("foc-probe" if fixture == "standard" else f"foc-probe-{fixture}")
        script_names = ["run_foc_host.py", "foc_probe.py", "foc_cache.py"]
        if partial:
            script_names.append("foc_partial.py")
        command = [
            "bwrap", "--unshare-all", "--new-session", "--die-with-parent", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib", "/lib64", "--dev", "/dev", "--dir", "/dev/shm",
            "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/run",
            "--ro-bind", "/sys/devices/system/cpu", "/sys/devices/system/cpu",
            "--ro-bind", str(passwd), "/etc/passwd", "--ro-bind", str(group), "/etc/group",
            "--ro-bind", str(machine_id), "/etc/machine-id",
            "--ro-bind", str(pair), str(pair), "--ro-bind", str(wine), str(wine),
            "--bind", str(output), str(output), "--chdir", str(output),
            "--setenv", "PATH", "/usr/bin", "--setenv", "PYTHONPATH", str(scripts),
        ]
        for script in script_names:
            path = str(scripts / script)
            command.extend(("--ro-bind", path, path))
        for variant in ("original", "changed"):
            path = str(fixtures / variant / "focprobe.exe")
            command.extend(("--ro-bind", path, path))
        command.extend((
            "--", "/usr/bin/python3", "-B", "-c",
            "import sys; from run_foc_host import worker; raise SystemExit(worker(*sys.argv[1:]))",
            str(pair), str(wine), str(output), str(state), str(timeout), fixture,
        ))
        return subprocess.run(command, check=False).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pair_dir", type=Path)
    parser.add_argument("wine_dir", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--timeout", type=int, default=90, help="per-command timeout in seconds")
    fixtures = parser.add_mutually_exclusive_group()
    fixtures.add_argument("--wide", action="store_true", help="use the multi-page probes in build/foc-probe-wide")
    fixtures.add_argument("--large", action="store_true", help="use the 4096-target probes in build/foc-probe-large")
    fixtures.add_argument("--partial", action="store_true", help="check mixed FXCC and JIT coverage")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    os.umask(0o077)
    try:
        return run_sandbox(
            args.pair_dir.resolve(), args.wine_dir.resolve(), args.output_dir.resolve(), args.timeout, args.wide, args.large, args.partial,
        )
    except (OSError, ValueError) as exc:
        print(f"FOC host run failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
