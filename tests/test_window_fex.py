from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import window_fex as fex


class WindowFexTest(unittest.TestCase):
    desktop = (b"Exec=wine StratosUITest.exe\nmapMergeShim=1\nstratosWindow=1\n"
               b"envVars=FEX_MAXINST=500 FEX_APP_CONFIG=C:/stratos-xr/fex-window.json "
               b"LD_PRELOAD=libmap_merge_shim.so:libstratos_pages.so\n")
    binary = b"MZ".ljust(64) + b"Wine builtin DLL\0FEX_REUSEDEBUGBUFFER\0"

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.target = root / fex.TARGET
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"test")
        for name, data in (("current", b"test"), ("window-current", self.binary)):
            lib = root / "build/fibers" / name / fex.BINARY
            lib.parent.mkdir(parents=True)
            lib.write_bytes(data)

        def shell(cmd, data=None):
            return subprocess.check_output(["sh", "-ec", cmd], cwd=root, input=data)

        mock = patch.multiple(fex, private=shell, ROOT=root)
        mock.start()
        self.addCleanup(mock.stop)

    def test_install_and_restore(self):
        fex.runtime("install")
        self.assertEqual(self.target.read_bytes(), self.binary)
        fex.runtime("restore")
        self.assertEqual(self.target.read_bytes(), b"test")

    def test_foreign_runtime_untouched(self):
        fex.runtime("install")
        self.target.write_bytes(b"changed")
        for action in ("install", "restore"):
            with self.assertRaises(subprocess.CalledProcessError):
                fex.runtime(action)
            self.assertEqual(self.target.read_bytes(), b"changed")

    def test_profile(self):
        self.assertEqual(fex.variant(self.desktop), self.desktop.replace(b"fex-window", b"fex-reuse"))
        for marker in (b"stratosWindow=1", b"mapMergeShim=1", b"libstratos_pages.so", b"fex-window"):
            with self.assertRaises(ValueError):
                fex.variant(self.desktop.replace(marker, b""))
        with self.assertRaises(ValueError):
            fex.variant(self.desktop.replace(b"envVars=", b"envVars=FEX_REUSEDEBUGBUFFER=1 "))
