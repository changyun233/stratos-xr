"""Exercise the PE installer against temporary files only."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import arm64ec
from tests.test_phase1 import LocalContainer


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.root = root
        self.p = LocalContainer(root)
        self.p.home = "prefix"
        self.p.drive = "prefix/drive_c"
        self.p.shell = lambda _: ""
        run = self.p.private
        self.p.private = lambda cmd, data=None: run(f"cd {root}; {cmd}", data)
        marker = root / self.p.drive / "Program Files (x86)/Steam/.stratos-1769731672"
        marker.parent.mkdir(parents=True)
        marker.touch()
        system = root / self.p.drive / "windows/system32"
        system.mkdir(parents=True)
        stock = root / "files/contents/Proton/11.0-2-arm64ec-7/lib/wine/aarch64-windows"
        stock.mkdir(parents=True)
        self.targets = [stock / "ntdll.dll", system / "ntdll.dll", system / "libarm64ecfex.dll"]
        self.original = [b"wine", b"wine", b"fex"]
        for path, data in zip(self.targets, self.original):
            path.write_bytes(data)
        for folder, name in [("wine-build/dlls/ntdll/aarch64-windows", "ntdll.dll"),
                             ("fexbuild/Bin", "libarm64ecfex.dll")]:
            (root / folder).mkdir(parents=True)
            (root / folder / name).write_bytes(b"MZ".ljust(64) + b"Wine builtin DLL\0" + name.encode())
        change = patch.multiple(arm64ec, BUILD=root, NTDLL=hashlib.sha256(b"wine").hexdigest(),
                                FEX=hashlib.sha256(b"fex").hexdigest())
        change.start()
        self.addCleanup(change.stop)

    def test_repeat_and_restore(self):
        arm64ec.deploy(self.p, False)
        arm64ec.deploy(self.p, False)
        for target in self.targets:
            self.assertTrue(target.read_bytes().endswith(target.name.encode()))
        arm64ec.deploy(self.p, True)
        self.assertEqual([t.read_bytes() for t in self.targets], self.original)

    def test_unknown_file_and_running_session(self):
        self.targets[-1].write_bytes(b"unknown")
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            arm64ec.deploy(self.p, False)
        self.assertEqual(self.targets[0].read_bytes(), b"wine")
        self.assertEqual(self.targets[-1].read_bytes(), b"unknown")
        self.p.shell = lambda _: "123"
        with self.assertRaisesRegex(ValueError, "active"):
            arm64ec.deploy(self.p, False)

    def test_optional_dxvk_uses_same_restore(self):
        video = self.root / "build/video/proton-dxvk/src"
        system = self.targets[-1].parent
        for name in ("d3d11", "dxgi"):
            (system / (name + ".dll")).write_bytes(name.encode())
            (video / name).mkdir(parents=True)
            (video / name / (name + ".dll")).write_bytes(b"MZ" + name.encode())
        with patch.multiple(arm64ec, ROOT=self.root,
                            D3D11=hashlib.sha256(b"d3d11").hexdigest(),
                            DXGI=hashlib.sha256(b"dxgi").hexdigest()):
            arm64ec.deploy(self.p, False, True)
            self.assertEqual((system / "dxgi.dll").read_bytes(), b"MZdxgi")
            arm64ec.deploy(self.p, True)
            self.assertEqual((system / "dxgi.dll").read_bytes(), b"dxgi")
            self.assertEqual((system / "d3d11.dll").read_bytes(), b"d3d11")

    def test_vkd3d_backup_slots_independent_of_dxvk(self):
        graphics = self.root / "build/video/proton-vkd3d/libs"
        system = self.targets[-1].parent
        for name in ("d3d12", "d3d12core"):
            (system / (name + ".dll")).write_bytes(name.encode())
            (graphics / name).mkdir(parents=True)
            (graphics / name / (name + ".dll")).write_bytes(b"MZ" + name.encode())
        with patch.multiple(arm64ec, ROOT=self.root,
                            D3D12=hashlib.sha256(b"d3d12").hexdigest(),
                            D3D12CORE=hashlib.sha256(b"d3d12core").hexdigest()):
            arm64ec.deploy(self.p, False, vkd3d=True)
            self.assertEqual((system / "d3d12core.dll").read_bytes(), b"MZd3d12core")
            self.assertFalse((self.root / self.p.home / ".stratos-arm64ec/active-3").exists())
            arm64ec.deploy(self.p, True)
            self.assertEqual((system / "d3d12core.dll").read_bytes(), b"d3d12core")
            self.assertEqual((system / "d3d12.dll").read_bytes(), b"d3d12")
