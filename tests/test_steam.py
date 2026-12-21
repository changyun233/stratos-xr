"""Offline coverage of the Steam integration. No account or network required."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import phase1, steam
from tests.test_phase1 import LocalContainer


class SteamTests(unittest.TestCase):
    def test_display_mode_follows_the_launch_not_the_headset(self):
        for login in (True, False):
            self.assertIn(b"\nstratosWindow=1\n", steam.profile(3, login))
            self.assertIn(b"\nstratosWindow=0\n", steam.profile(4, login, vr_test=True))
        for probe in (True, False):
            self.assertIn(b"\nstratosWindow=1\n", phase1.shortcut(3, probe))

    def test_fex_cache_is_game_only_and_opt_in(self):
        self.assertIn(b"FEX_DISKCACHE=0", steam.profile(3, True))
        for login, vr in ((False, False), (True, True), (False, True)):
            with self.assertRaises(ValueError):
                steam.profile(3, login, vr_test=vr, fex_cache=True)
        data = steam.profile(3, True, fex_cache=True)
        self.assertNotIn(b"FEX_DISKCACHE=", data)
        self.assertIn(b"FEX_APP_CONFIG=C:/stratos-xr/fex-window.json", data)
        self.assertIn(b"FEX_MAXINST=500", data)
        self.assertIn(b"FEX_TSOENABLED=1", data)
        self.assertIn(b"mapMergeShim=1", data)
        self.assertIn(b"dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120", data)
        p = LocalContainer(self.root)
        root = Path(p.base)
        root.mkdir()
        steam.stage_fex_cache(p)
        config = json.loads((root / "fex-window.json").read_text())
        self.assertEqual(config["Config"]["DiskCache"], "0")
        self.assertEqual(list(config["AppOverrides"]), [phase1.EXE])
        msfs = config["AppOverrides"][phase1.EXE]
        self.assertEqual(msfs["DiskCache"], "1")
        self.assertEqual(msfs["DiskCachePath"], "C:/stratos-xr/fex-msfs/")
        cache = root / "fex-msfs"
        (cache / "existing.foz").write_bytes(b"cache")
        steam.stage_fex_cache(p)
        self.assertEqual((cache / "existing.foz").read_bytes(), b"cache")
        (root / "fex-window.json.tmp").symlink_to(cache / "existing.foz")
        with self.assertRaises(subprocess.CalledProcessError):
            steam.stage_fex_cache(p)

    def test_spirv_cache_is_separate_and_explicit(self):
        for login, vr_test in [(False, False), (False, True), (True, False)]:
            with self.assertRaises(ValueError):
                steam.profile(4, login, vr_test=vr_test, spirv_cache=True)
        normal = steam.profile(4, True, vr_test=True)
        trial = steam.profile(4, True, vr_test=True, spirv_cache=True)
        self.assertIn(rb"VKD3D_SHADER_CACHE_PATH=C:\stratos-xr\vkd3d-cache ", normal)
        self.assertNotIn(b"shader_module_identifier", normal)
        self.assertIn(rb"VKD3D_SHADER_CACHE_PATH=C:\stratos-xr\vkd3d-spirv ", trial)
        self.assertIn(b"VK_EXT_fragment_shader_interlock,VK_EXT_shader_module_identifier ", trial)
        self.assertNotIn(b"pipeline_library_app_cache", trial)
        self.assertEqual(trial.count(b"VKD3D_SHADER_CACHE_PATH="), 1)
        self.assertIn(b"dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120", trial)

    def test_vr_test_uses_its_own_client_launcher(self):
        for login in (True, False):
            desktop = steam.profile(4, login, vr_test=True)
            self.assertIn(b"StratosLight.exe", desktop)
            self.assertIn(b"container_id=4", desktop)
            self.assertNotIn(b"StratosUI", desktop)
            self.assertNotIn(b"MADEIRA_STEAM_HOST_CLIENT_DIR=", desktop)
            self.assertNotIn(b"StratosLight.exe", steam.profile(3, login))
        with self.assertRaises(ValueError):
            steam.profile(4, True, True, vr_test=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "appmanifest_2537590.acf").write_text(
            '"AppState"\n{\n"appid" "2537590"\n"StateFlags" "4"\n"installdir" "MSFS2024"\n'
            '"SizeOnDisk" "21"\n"buildid" "123"\n"LastOwner" "private"\n'
            '"LauncherPath" "/private/host"\n"InstalledDepots"\n{\n"2537591"\n'
            '{\n"manifest" "456"\n"size" "21"\n}\n}\n"UserConfig"\n{\n'
            '"language" "schinese"\n}\n}\n')
        self.stamp = "2537590 123 21 3"

    def test_manifest_keeps_only_game_metadata(self):
        manifest = steam.game_manifest(self.root, self.stamp).decode()
        self.assertIn('"manifest" "456"', manifest)
        self.assertIn('"language" "schinese"', manifest)
        self.assertNotIn("LastOwner", manifest)
        self.assertNotIn("private", manifest)
        self.assertNotIn("LauncherPath", manifest)
        for stamp in ("1 123 21 3", "2537590 999 21 3", "2537590 123 42 3"):
            with self.assertRaises(ValueError):
                steam.game_manifest(self.root, stamp)

    def test_login_profile_does_not_log_or_imitate_steam(self):
        for login in (True, False):
            data = steam.profile(3, login).decode()
            self.assertIn("PROTON_DISABLE_LSTEAMCLIENT=1", data)
            self.assertIn("mapMergeShim=1", data)
            self.assertIn("dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120", data)
            self.assertIn("dockhost.exe", data)
            self.assertNotIn("SteamAppId=", data)
            self.assertNotIn(phase1.LAUNCHER, data)
            self.assertNotIn("TOKEN", data)
            self.assertEqual("MADEIRA_DOCK_AUTH_FILE=" in data, login)
            self.assertEqual("MADEIRA_STEAM_HOST_LAUNCH=1" in data, login)
            self.assertEqual("MADEIRA_STEAM_HOST_LOGIN=1" in data, login)
            self.assertEqual("stratosDiagnostics=0" in data, login)
            self.assertEqual("VKD3D_SHADER_MODEL=6_7" in data, login)
            self.assertEqual("VKD3D_FEATURE_LEVEL=12_1" in data, login)
            self.assertEqual("VKD3D_DISABLE_EXTENSIONS=VK_EXT_fragment_shader_interlock" in data, login)
            self.assertEqual("JSC_useJIT=false" in data, login)
            self.assertEqual("JSC_useLLInt=true" in data, login)
            if login:
                self.assertIn("WINEDEBUG=-all ", data)
                self.assertIn("MADEIRA_STEAM_HOST_APPID=2537590", data)
        self.assertFalse(any("steamwebhelper" in f.lower() for f in steam.CLIENT))

    def test_debug_session_avoids_high_frequency_exception_trace(self):
        shortcut = steam.profile(3, True, True).decode()
        self.assertIn("stratosDiagnostics=1", shortcut)
        self.assertIn("err+seh", shortcut)
        self.assertIn("StratosNetHost.exe", shortcut)
        self.assertNotIn("StratosNetHost.exe", steam.profile(3, True).decode())
        self.assertNotIn("trace+winhttp", shortcut)
        self.assertNotIn("trace+wininet", shortcut)
        self.assertNotIn("trace+seh", shortcut)
        self.assertNotIn("debug-session", shortcut)
        self.assertNotIn("VKD3D_SHADER_MODEL", phase1.shortcut(3, True).decode())

    def test_library_alias_does_not_duplicate_files_or_replace_updates(self):
        p = LocalContainer(self.root)
        p.id = 3
        p.home = str(self.root)
        p.drive = str(self.root)
        p.desktop = str(self.root)
        (self.root / ".fex-emu/AppConfig").mkdir(parents=True)
        game = Path(p.base) / "MSFS2024"
        game.mkdir(parents=True)
        (game / phase1.EXE).write_bytes(b"game")
        (Path(p.base) / "MSFS2024.build").write_text(self.stamp)
        steam.prepare_game(p, self.root)
        library = self.root / steam.STEAM / "steamapps"
        alias = library / "common/MSFS2024"
        self.assertTrue(alias.samefile(game))
        self.assertTrue((alias / phase1.EXE).samefile(game / phase1.EXE))
        manifest = library / "appmanifest_2537590.acf"
        managed = manifest.read_bytes().replace(b'"universe"', b'"LastOwner" "private"\n    "universe"')
        manifest.write_bytes(managed)
        host = self.root / manifest.name
        host.write_bytes(host.read_bytes().replace(b'"123"', b'"124"'))
        steam.prepare_game(p, self.root)
        self.assertEqual(manifest.read_bytes(), managed)
        alias.unlink()
        alias.mkdir()
        with self.assertRaises(subprocess.CalledProcessError):
            steam.prepare_game(p, self.root)

    def test_device_manifest_must_match_staged_game(self):
        p = LocalContainer(self.root)
        Path(p.base).mkdir()
        (Path(p.base) / "MSFS2024.build").write_text(self.stamp)
        manifest = Path(p.base) / "appmanifest_2537590.acf"
        valid = steam.game_manifest(self.root, self.stamp)
        for data in (b"", b"malformed", valid.replace(b'"123"', b'"124"'),
                     valid.replace(b'"StateFlags" "4"', b'"StateFlags" "6"')):
            manifest.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "staged game"):
                steam.manifest_for_launch(p, self.root, str(manifest))
            self.assertEqual(manifest.read_bytes(), data)
        manifest.unlink()
        (Path(p.base) / "MSFS2024.build").write_text("2537590 122 21 3")
        with self.assertRaisesRegex(ValueError, "staged game"):
            steam.manifest_for_launch(p, self.root, str(manifest))
        self.assertFalse(manifest.exists())

    def test_failed_probe_cannot_start_login(self):
        p = LocalContainer(self.root)
        with patch.object(p, "private", return_value=""):
            with self.assertRaisesRegex(ValueError, "probe first"):
                steam.launch(p, self.root)

    def test_session_request_is_private_and_scoped(self):
        p = LocalContainer(self.root)
        p.id = 3
        with patch.object(p, "put") as put, patch.object(p, "shell", return_value="") as shell:
            for action in ("resume", "fresh", "forget"):
                steam.request_session(p, action)
                put.assert_called_with("files/stratos-request-3", (action + "\n").encode("ascii"))
                command = shell.call_args.args[0]
                self.assertIn("--ei container_id 3", command)
                self.assertNotIn(action, command)
                self.assertNotIn("steam-session", command)
            with self.assertRaises(ValueError):
                steam.request_session(p, "invalid")
            self.assertEqual(put.call_count, 3)
            self.assertEqual(shell.call_count, 3)

    def test_stage_only_shared_depot_used_by_game(self):
        p = LocalContainer(self.root)
        drive = self.root / "drive_c"
        p.drive = str(drive)
        source = self.root / "common/Steamworks Shared/_CommonRedist/vcredist/2022"
        source.mkdir(parents=True)
        (self.root / "appmanifest_228980.acf").write_text(
            '"appid" "228980"\n"StateFlags" "4"\n"buildid" "42"\n'
            '"installdir" "Steamworks Shared"\n"LastOwner" "private"\n'
            '"228988" { "manifest" "655" "size" "120" }\n'
            '"228989" { "manifest" "656" "size" "5" }\n')
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            steam.prepare_redist(p, self.root)
        for name in ("VC_redist.x64.exe", "VC_redist.x86.exe", "installscript.vdf",
                     "Microsoft Visual C++ 2022 x64.cmd", "Microsoft Visual C++ 2022 x86.cmd"):
            (source / name).write_bytes(b"x")
        steam.prepare_redist(p, self.root)
        apps = drive / steam.STEAM / "steamapps"
        manifest = (apps / "appmanifest_228980.acf").read_text()
        self.assertIn("228989", manifest)
        self.assertNotIn("228988", manifest)
        self.assertNotIn("private", manifest)
        self.assertEqual((apps / source.relative_to(self.root) / "VC_redist.x64.exe").read_bytes(), b"x")
