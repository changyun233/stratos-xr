import base64
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import phase1, window_1080, window_fex, window_pages, window_rebind as rebind


APPDIR = "/data/user/0/com.winlator.cmod"
OLD = "/data/app/~~old-install==/com.winlator.cmod-old-key==/lib/arm64"
NEW = "/data/app/~~new-install==/com.winlator.cmod-new-key==/lib/arm64"
NEXT = "/data/app/com.winlator.cmod-next-key/lib/arm64"
BASE = NEW.removesuffix("/lib/arm64") + "/base.apk"
SHIM_SHA = "a" * 64


def profiles(libdir, *, crlf=False):
    ui = phase1.shortcut(4, False, host="StratosUITest.exe", extra_env={
        "FEX_APP_CONFIG": "C:/stratos-xr/fex-window.json",
        "FEX_MAXINST": "500",
    })
    if crlf:
        ui = ui.replace(b"\n", b"\r\n")
    ui = window_pages.profile(ui, APPDIR, libdir, True)
    view = window_fex.variant(ui, "view")
    native = window_1080.shortcut(view)
    return dict(zip(rebind.TARGETS, (ui, view, native)))


def mock_capture(content):
    lines = [APPDIR.encode()]
    for i, name in enumerate(rebind.TARGETS, 1):
        if name not in content:
            lines.append(b"absent")
        else:
            data = content[name]
            lines += [f"1:{i}:10012:600:1:{len(data)}:100:100".encode(), base64.b64encode(data)]
    return b"\n".join(lines) + b"\n"


class RebindTest(unittest.TestCase):
    def test_replaces_only_the_managed_library_slot(self):
        old = profiles(OLD, crlf=True)
        expected = profiles(NEW, crlf=True)
        saved = rebind.parse_capture(mock_capture(old))[1]
        changes = rebind.plan(saved, APPDIR, NEW)
        self.assertEqual(changes, expected)
        self.assertEqual(rebind.plan(rebind.parse_capture(mock_capture(expected))[1], APPDIR, NEW), {})
        ui = old[rebind.TARGETS[0]]
        env = next(row for row in ui.splitlines() if row.startswith(b"envVars="))
        comment = b"# prior data " + env + b"\r\n"
        self.assertEqual(rebind.rebind(comment + ui, rebind.TARGETS[0], APPDIR, NEW),
                         comment + expected[rebind.TARGETS[0]])

    def test_rejects_structural_and_foreign_inputs(self):
        name = rebind.TARGETS[0]
        ui = profiles(OLD)[name]
        for other in (
            ui.replace(b"container_id=4", b"container_id=3"),
            ui.replace(b"mapMergeShim=1", b"mapMergeShim=0"),
            ui.replace(b"wine C:", b"other.exe C:"),
            ui.replace(b"envVars=", b"envVars=LD_PRELOAD=evil.so "),
            ui.replace(b"envVars=", b"envVars=GUEST_PROGRAM_LAUNCHER_COMMAND=evil "),
            ui.replace(b"envVars=", b"envVars=LD_LIBRARY_PATH=evil "),
            ui.replace(b"envVars=", b"envVars=LD_PRELOAD=foo\n envVars="),
            ui.replace(OLD.encode(), OLD.replace("com.winlator.cmod", "com.foreign").encode()),
            ui.replace(OLD.encode(), OLD.replace("lib/arm64", "lib/../lib/arm64").encode()),
            ui.replace(b"FEX_MAXINST=500", b"FEX_MAXINST=300"),
            ui.replace(b"libevshim.so", b"libother.so"),
        ):
            with self.subTest(fragment=other[:40]), self.assertRaises(ValueError):
                rebind.rebind(other, name, APPDIR, NEW)

    def test_preserves_relationship_to_launched_1080_profile(self):
        old = profiles(OLD)
        old[rebind.TARGETS[2]] = old[rebind.TARGETS[2]].replace(b"VKD3D_WINDOW_PRESENT=1", b"VKD3D_WINDOW_PRESENT=0")
        with self.assertRaisesRegex(ValueError, "1080"):
            rebind.plan(rebind.parse_capture(mock_capture(old))[1], APPDIR, NEW)

        view_only_diff = profiles(OLD)
        view_only_diff[rebind.TARGETS[1]] = profiles(NEW)[rebind.TARGETS[1]]
        changes = rebind.plan(rebind.parse_capture(mock_capture(view_only_diff))[1], APPDIR, NEW)
        self.assertEqual(set(changes), {rebind.TARGETS[0], rebind.TARGETS[2]})

    def test_package_report_rejects_other_installs_and_traversal(self):
        sibling = BASE.removesuffix("/base.apk") + "/split_config.arm64_v8a.apk"
        self.assertEqual(rebind.apk_base(f"package:{BASE}\npackage:{sibling}\n".encode()), BASE)
        for data in (
            f"package:{BASE}\npackage:{BASE}\n",
            f"package:{BASE}\npackage:{sibling.replace('new-key', 'elsewhere')}\n",
            f"package:{BASE.replace('com.winlator.cmod', 'com.foreign')}\n",
            f"package:{BASE.replace('/base.apk', '/../base.apk')}\n",
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                rebind.apk_base(data.encode())

    def test_audit_and_apply_do_not_pass_unrecognized_hardware_desktop_names(self):
        class Device:
            def __init__(self):
                self.operations = []

            def shell(self, cmd):
                self.operations.append(cmd)
                return f"package:{BASE}\n".encode()

            def private(self, cmd, data=None):
                self.operations.append((cmd, data))
                if data is None:
                    return mock_capture(profiles(OLD))
                return b"txn.a12b34\n"

        dev = Device()
        report = rebind.run(dev, SHIM_SHA)
        self.assertEqual(list(report["desktops"].values()), ["stale"] * 3)
        self.assertIsNone(dev.operations[1][1])
        self.assertEqual(len(dev.operations), 2)
        self.assertIn(SHIM_SHA, dev.operations[1][0])
        report = rebind.run(dev, SHIM_SHA, apply=True)
        payload = dev.operations[-1][1]
        self.assertEqual(list(report["desktops"].values()), ["rebound"] * 3)
        self.assertEqual([base64.b64decode(s) for s in payload.splitlines()], list(profiles(NEW).values()))
        self.assertNotIn("StratosHW", dev.operations[-1][0])

    def test_idle_guard_rejects_any_other_process_with_the_application_uid(self):
        idle = "idle() {" + rebind.shell_guard(BASE, SHIM_SHA).split("idle() {", 1)[1].split("package() {", 1)[0]
        for extra, expected in (("", 0), ("1234 1212 1211", 1), ("u0_a123 1212 1211", 1)):
            command = """set -eu
set -o pipefail
owner=1234
ps() {
    printf 'UID PID PPID\\n1234 %s 999\\n1234 1210 %s\\n' "$$" "$$"
    """ + (f"printf '%s\\n' '{extra}'" if extra else ":") + "\n}\n" + idle + "idle"
            outcome = subprocess.run(["bash", "-c", command], capture_output=True, check=False)
            self.assertEqual(outcome.returncode, expected)

    def test_shell_guard_checks_active_package_and_actual_elf_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            private = root / "private"
            (private / rebind.DESKTOP).mkdir(parents=True)
            (private / rebind.HOME).with_name("xuser").symlink_to("./xuser-4")
            (private / rebind.HOME / ".stratos-ui-test").touch()
            build = private / rebind.DRIVE / "stratos-xr" / "MSFS2024.build"
            build.parent.mkdir()
            build.write_text("build\n")
            apk = root / BASE.lstrip("/")
            shim = apk.parent / "lib/arm64" / rebind.SHIM
            shim.parent.mkdir(parents=True)
            elf = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x03\x00\xb7\x00"
            shim.write_bytes(elf)
            guard = rebind.shell_guard(BASE, rebind.sha(elf))
            guard = guard.replace(APPDIR, str(private)).replace("/data/app", str(root / "data/app"))
            prefix = r'''
ps() { printf 'UID PID PPID\n%s %s 999\n' "$(id -u)" "$$"; }
pm() { printf 'package:%s\n' "$mock_apk"; }
'''

            def validate(base=apk):
                command = "mock_apk=" + rebind.q(str(base)) + "\n" + prefix + guard
                return subprocess.run(["bash", "-c", command], cwd=private, capture_output=True).returncode

            self.assertEqual(validate(), 0)
            self.assertNotEqual(validate(apk.with_name("moved-base.apk")), 0)
            shim.write_bytes(elf + b"changed")
            self.assertNotEqual(validate(), 0)
            shim.unlink()
            self.assertNotEqual(validate(), 0)


class TransactionTest(unittest.TestCase):
    GUARD = """set -eu
set -o pipefail
umask 077
owner=$(id -u)
digest() { sha256sum "$1" | cut -d ' ' -f 1; }
identity() { stat -c '%d:%i:%u:%a:%h:%s:%Y:%Z' "$1"; }
plain() { test -f "$1" && test ! -L "$1" && test "$(stat -c '%u:%h' "$1")" = "$owner:1"; }
idle() { :; }
package() { :; }
"""

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.desktop = self.root / "desktop"
        self.desktop.mkdir()
        self.state = self.root / "state"
        self.original = profiles(OLD)
        for name, data in self.original.items():
            path = self.desktop / name
            path.write_bytes(data)
            path.chmod(0o640)

    def snapshot(self):
        return {
            p.name: rebind.Saved(subprocess.check_output(
                ["stat", "-c", "%d:%i:%u:%a:%h:%s:%Y:%Z", p], text=True
            ).strip(), p.read_bytes())
            for p in sorted(self.desktop.iterdir())
        }

    def transact(self, saved, new, hook=""):
        changes = rebind.plan(saved, APPDIR, new)
        with patch.multiple(rebind, DESKTOP="desktop", SAVE="state"):
            command = self.GUARD + hook + rebind.transaction_shell(saved, changes)
        payload = b"".join(base64.b64encode(data) + b"\n" for data in changes.values())
        return subprocess.run(["bash", "-c", command], cwd=self.root, input=payload, capture_output=True, check=False)

    def test_second_rebind_keeps_first_and_per_run_backups(self):
        first = self.transact(self.snapshot(), NEW)
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.transact(self.snapshot(), NEXT)
        self.assertEqual(second.returncode, 0, second.stderr)
        out = second.stdout.decode().strip()
        for name, expected in profiles(NEXT).items():
            current = self.desktop / name
            self.assertEqual(current.read_bytes(), expected)
            self.assertEqual(current.stat().st_mode & 0o777, 0o640)
            self.assertEqual((self.state / "first" / name / "desktop").read_bytes(), self.original[name])
            self.assertEqual((self.state / out / "before" / name).read_bytes(), profiles(NEW)[name])

    def test_replaced_file_same_bytes_refuses_identity_change(self):
        saved = self.snapshot()
        path = self.desktop / rebind.TARGETS[0]
        other = self.root / "replacement"
        other.write_bytes(path.read_bytes())
        other.chmod(0o640)
        other.replace(path)
        self.assertNotEqual(self.transact(saved, NEW).returncode, 0)
        self.assertFalse(self.state.exists())

    def test_partial_commit_rolls_back_when_still_idle(self):
        hook = """fail_once=1
mv() {
    dest="${@: -1}"
    if test "$dest" = desktop/StratosView.desktop && test "$fail_once" = 1; then
        fail_once=0
        return 17
    fi
    command mv "$@"
}
"""
        result = self.transact(self.snapshot(), NEW, hook)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.state / "lock").exists())
        self.assertEqual({name: p.data for name, p in self.snapshot().items()}, self.original)

    def test_process_start_during_batch_stops_writes_and_retains_recovery(self):
        changed = rebind.TARGETS[0]
        hook = """idle() {
    if test -f running; then exit 1; fi
}
mv() {
    command mv "$@" || return "$?"
    if test "${@: -1}" = desktop/StratosUITest.desktop; then touch running; fi
}
"""
        result = self.transact(self.snapshot(), NEW, hook)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.state / "lock").is_dir())
        archive, = self.state.glob("txn.*")
        self.assertFalse((archive / "committed").exists())
        for name, old in self.original.items():
            self.assertEqual((archive / "before" / name).read_bytes(), old)
            expected = profiles(NEW)[name] if name == changed else old
            self.assertEqual((self.desktop / name).read_bytes(), expected)


if __name__ == "__main__":
    unittest.main()
