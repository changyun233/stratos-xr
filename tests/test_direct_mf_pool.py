import hashlib
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import direct_mf_pool as direct


class DirectMfPoolTest(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        home = self.root / direct.fex.HOME
        home.mkdir(parents=True)
        (home.parent / "xuser").symlink_to("./xuser-4")
        (home / ".stratos-ui-test").touch()
        work = self.root / direct.DIRECT
        work.mkdir(parents=True)
        (work.parent / ".stratos-test").touch()
        (work.parent.parent / "MSFS2024.build").write_text("fixture\n")
        shortcut = self.root / direct.fex.SHORTCUT
        shortcut.parent.mkdir(parents=True)
        shortcut.write_text("fixture\n")
        self.stock, self.candidate, self.unix_data = b"stock", b"candidate", b"unix"
        self.target = self.root / direct.pool.TARGET
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(self.stock)
        self.unix = self.root / direct.pool.LIB
        self.unix.parent.mkdir(parents=True)
        self.unix.write_bytes(self.unix_data)
        self.backup = self.root / direct.BACKUP
        pair = self.root / direct.PAIR
        self.paired_pe = pair / "aarch64-windows" / f"{direct.pool.MODULE}.dll"
        self.paired_unix = pair / "aarch64-unix" / f"{direct.pool.MODULE}.so"
        commands = self.root / "bin"
        commands.mkdir()
        for name, body in {
            "ps": 'printf "%s\\n" "$TEST_PROCESSES"',
            "pidof": "exit 1",
        }.items():
            script = commands / name
            script.write_text(f"#!/bin/sh\n{body}\n")
            script.chmod(0o700)
        self.env = dict(os.environ, PATH=f"{commands}:{os.environ['PATH']}", TEST_PROCESSES="NAME")
        patcher = patch.object(direct.fex, "private", side_effect=self.run_script)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_script(self, script, data=None):
        for digest, fixture in ((direct.pool.STOCK, self.stock), (direct.pool.EXPECTED, self.candidate),
                             (direct.pool.UNIX, self.unix_data)):
            script = script.replace(digest, hashlib.sha256(fixture).hexdigest())
        return subprocess.check_output(["sh", "-ec", direct.fex.READY + script],
                                       cwd=self.root, env=self.env, input=data, stderr=subprocess.PIPE)

    def prepare(self):
        direct.switch("prepare")
        direct.switch("stage", self.candidate)

    def test_prepares_installs_checks_and_restores_only_managed_pe(self):
        self.assertIn("before=", direct.switch("verify-stock"))
        self.prepare()
        self.assertEqual(self.backup.read_bytes(), self.stock)
        self.assertEqual(self.paired_unix.read_bytes(), self.unix_data)
        direct.switch("install")
        self.assertEqual(self.target.read_bytes(), self.candidate)
        direct.switch("verify-active")
        direct.switch("restore")
        self.assertEqual(self.target.read_bytes(), self.stock)
        self.assertEqual(self.backup.read_bytes(), self.stock)
        direct.switch("restore")

    def test_rejects_nonidle_foreign_digest_and_wrong_prefix(self):
        self.prepare()
        self.env["TEST_PROCESSES"] = r"C:\dir\WinHandler.exe"
        with self.assertRaises(subprocess.CalledProcessError):
            direct.switch("install")
        self.env["TEST_PROCESSES"] = "NAME"
        self.target.write_bytes(b"foreign")
        with self.assertRaises(subprocess.CalledProcessError):
            direct.switch("restore")
        self.assertEqual(self.target.read_bytes(), b"foreign")
        self.target.write_bytes(self.stock)
        home_link = (self.root / direct.fex.HOME).parent / "xuser"
        home_link.unlink()
        home_link.symlink_to("./xuser-5")
        with self.assertRaises(subprocess.CalledProcessError):
            direct.switch("verify-stock")

    def test_rejects_unix_mismatch_and_replaced_backup(self):
        self.prepare()
        with self.assertRaises(subprocess.CalledProcessError):
            direct.switch("stage", b"unknown candidate")
        self.assertEqual(self.paired_pe.read_bytes(), self.candidate)
        self.paired_unix.write_bytes(b"wrong")
        with self.assertRaises(subprocess.CalledProcessError):
            direct.switch("install")
        self.paired_unix.write_bytes(self.unix_data)
        direct.switch("install")
        self.backup.unlink()
        self.backup.symlink_to(self.target)
        with self.assertRaises(subprocess.CalledProcessError):
            direct.switch("restore")
        self.assertEqual(self.target.read_bytes(), self.candidate)


if __name__ == "__main__":
    unittest.main()
