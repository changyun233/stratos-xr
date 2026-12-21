from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from scripts.window_pages import profile


class ProfileTest(unittest.TestCase):
    base = (b"[Desktop Entry]\r\nExec=wine StratosUITest.exe\r\nmapMergeShim=1\r\n"
            b"stratosWindow=1\r\nenvVars=DXVK_CONFIG=dxgi.maxDeviceMemory=4096 FEX_TSOENABLED=1\r\n")
    app = "/data/user/0/com.winlator.cmod"
    native = "/data/app/~~test/com.winlator.cmod-1==/lib/arm64"

    def test_update_and_restore(self):
        enabled = profile(self.base, self.app, self.native, True)
        self.assertIn(b"libmap_merge_shim.so:", enabled)
        self.assertIn(b"libevshim.so:", enabled)
        self.assertEqual(profile(enabled, self.app, self.native, True), enabled)
        updated = profile(enabled, self.app, self.native.replace("test", "new"), True)
        self.assertNotIn(b"~~test", updated)
        self.assertEqual(profile(updated, self.app, self.native, False), self.base)

    def test_reject_unrelated_preloads_and_profiles(self):
        for data in (self.base.replace(b"stratosWindow=1", b"stratosWindow=0"),
                     self.base.replace(b"mapMergeShim=1", b"mapMergeShim=0"),
                     self.base.replace(b"StratosUITest.exe", b"Other.exe"),
                     self.base.replace(b"envVars=", b"envVars=LD_PRELOAD=other.so "),
                     self.base + b"envVars=second\r\n"):
            with self.assertRaises(ValueError):
                profile(data, self.app, self.native, True)


@unittest.skipUnless(sys.platform == "linux" and shutil.which("cc"), "Linux C compiler required")
class WindowPagesTest(unittest.TestCase):
    def test_private_pages_and_fallbacks(self):
        source = Path(__file__).resolve().with_name("pe-pages.c")
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", str(source),
                            "-ldl", "-o", "pages-test"], cwd=tmp, check=True)
            subprocess.run(["./pages-test"], cwd=tmp, check=True)
