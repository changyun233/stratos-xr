"""Host-only checks. No game, headset or Android SDK required."""
import contextlib
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import phase1


class LocalContainer(phase1.Pico):
    def __init__(self, root):
        self.base = str(root / "stratos-xr")
        self.sent = []

    def private(self, command, data=None):
        if command == "df -k .":
            return "device 10000000 1 9999999 1% /data"
        return subprocess.check_output(["sh", "-ec", command], input=data).decode().strip()

    def send_batch(self, game, files):
        for name in files:
            self.sent.append(name)
            shutil.copyfile(game / name, Path(self.base) / "MSFS2024.partial" / name)


class Phase1Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = self.root / "common" / "MSFS2024"
        self.game.mkdir(parents=True)
        for name in [phase1.EXE, "steam_api64.dll", "openxr_loader.dll"]:
            (self.game / name).write_bytes(b"example")
        (self.root / "appmanifest_2537590.acf").write_text(
            '"appid" "2537590"\n"StateFlags" "4"\n"installdir" "MSFS2024"\n'
            '"SizeOnDisk" "21"\n"buildid" "123"\n')
        self.pico = LocalContainer(self.root)
        capture = contextlib.redirect_stdout(io.StringIO())
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def test_stage_and_repeat(self):
        (self.game / "vkd3d-proton.cache").write_bytes(b"host")
        self.pico.stage(self.root)
        self.assertEqual(len(self.pico.sent), 3)
        self.assertNotIn("vkd3d-proton.cache", self.pico.sent)
        self.pico.stage(self.root)
        self.assertEqual(len(self.pico.sent), 3)

    def test_resume_from_complete_batch(self):
        base = Path(self.pico.base)
        partial = base / "MSFS2024.partial"
        partial.mkdir(parents=True)
        (base / "MSFS2024.build").write_text("2537590 123 21 3")
        (base / "MSFS2024.progress").write_text("1")
        shutil.copyfile(self.game / phase1.EXE, partial / phase1.EXE)
        self.pico.stage(self.root)
        self.assertEqual(self.pico.sent, ["openxr_loader.dll", "steam_api64.dll"])
        self.assertTrue((base / "MSFS2024" / phase1.EXE).is_file())

    def test_refuse_existing_unmanaged_install(self):
        path = Path(self.pico.base) / "MSFS2024"
        path.mkdir(parents=True)
        with self.assertRaises((ValueError, subprocess.CalledProcessError)):
            self.pico.stage(self.root)
        self.assertFalse(self.pico.sent)

    def test_refuse_external_source_or_cef(self):
        (self.game / "link").symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "symlink"):
            phase1.steam_source(self.root)
        (self.game / "link").unlink()
        (self.game / "SteamWebHelper.exe").touch()
        with self.assertRaisesRegex(ValueError, "SteamWebHelper"):
            phase1.steam_source(self.root)

    def test_shortcut_uses_separate_budgets_and_wine_escaping(self):
        data = phase1.shortcut(7, False).decode()
        self.assertIn("container_id=7\n", data)
        self.assertIn("Exec=wine C:" + "\\" * 4 + "stratos-xr", data)
        self.assertIn("mapMergeShim=1", data)
        self.assertIn("DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120", data)
        self.assertIn(r"VKD3D_SHADER_CACHE_PATH=C:\stratos-xr\vkd3d-cache", data)
        self.assertIn("VKD3D_CONFIG=no_upload_hvv ", data)
        self.assertNotIn("pipeline_library_app_cache", data)
        self.assertIn("SteamAppId=2537590", data)
        self.assertNotIn("XR_RUNTIME_JSON", data)
        self.assertIn(phase1.LAUNCHER, phase1.shortcut(7, False, True).decode())

    def test_diagnostic_failure_propagates(self):
        with patch.object(self.pico, "private", return_value="guestPid=0x123\nexitCode=0x00000001"):
            with self.assertRaisesRegex(ValueError, "did not exit cleanly"):
                self.pico.wait_report(False)
        with patch.object(self.pico, "private", return_value="D3D12CreateDevice_12_0=0x80004005"):
            with self.assertRaisesRegex(ValueError, "probe failed"):
                self.pico.wait_report(True)
