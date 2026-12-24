import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import xr_direct as xr

REPORT = "XR submit frames=2070 views=4 fps=73.46\nending test"
LOG = "StratosXR frames=2100 views=4 released=2098\nxrDestroyInstance success"
HOST = """v3 bridge connected
v3 draw success: drawn=1800 frame=1853 views=4 eye0=960x888 acquire=1 release=1
v3 xrEndFrame success: submitted=2100 drawn=2081 frame=2143 projections=2"""


class DirectTest(unittest.TestCase):
    @patch.object(xr.window_hwvideo, "stage_registry")
    def test_direct_video_uses_live_hardware_registry(self, stage):
        directory = "/data/user/0/com.winlator.cmod/files/imagefs/home/xuser-4/hwavc.abc123"
        stage.return_value = directory, xr.window_hwvideo.RANKS, "digest"
        desktop = "screenSize=1280x720\nenvVars=STRATOS_XR_AHB=1\n"
        media = xr.stage_hardware_video(desktop)
        stage.assert_called_once_with(gpu_color=True)
        entry = xr.apply_desktop_env(desktop, media, list(media))
        self.assertIn("STRATOS_XR_AHB=1", entry)
        self.assertIn("STRATOS_CODEC_BINDER=1", entry)
        self.assertNotIn("STRATOS_BOOT_VIDEO_FREEZE", entry)
        self.assertIn("GST_PLUGIN_FEATURE_RANK=stratosh264dec:512,", entry)
        for suffix in ("", "_1_0"):
            self.assertIn(f"GST_PLUGIN_SYSTEM_PATH{suffix}={directory}/empty", entry.split())
            self.assertIn(f"GST_PLUGIN_PATH{suffix}={directory}/plugins", entry.split())
            self.assertIn(f"GST_REGISTRY{suffix}={directory}/registry.bin", entry.split())
        for key in ("GST_PLUGIN_PATH", "STRATOS_CODEC_BINDER", "STRATOS_BOOT_VIDEO_FREEZE"):
            with self.assertRaises(ValueError):
                xr.stage_hardware_video(desktop.rstrip() + f" {key}=1")
        stage.assert_called_once()

    @patch("builtins.print")
    @patch.object(xr, "collect_codec_evidence")
    def test_verify_video_requires_runtime_evidence(self, collect, _print):
        args = xr.parse_args(["--verify-video", "1234"])
        collect.return_value = {"verified": False}
        with self.assertRaises(SystemExit) as failure:
            xr.verify_video(args.verify_video)
        self.assertEqual(failure.exception.code, 1)
        self.assertEqual(collect.call_args.args[0], 1234)
        self.assertEqual(collect.call_args.kwargs["expected_color_sha256"], xr.window_hwvideo.COLOR_SHA256)
        collect.return_value = {"verified": True}
        xr.verify_video(args.verify_video)

    def test_quad(self):
        self.assertTrue(xr.verified(REPORT, LOG, HOST, 4))
        self.assertFalse(xr.verified(REPORT, LOG, HOST, 2))

    def test_reject_incomplete(self):
        for bad in ("", HOST + "\nv3 bridge connected", HOST.replace("release=1", "release=0"),
                    HOST.replace("projections=2", "projections=1")):
            self.assertFalse(xr.verified(REPORT, LOG, bad, 4))
        self.assertFalse(xr.verified(REPORT, LOG.replace("released=2098", "released=0"), HOST, 4))
        self.assertFalse(xr.verified(REPORT, LOG.splitlines()[0], HOST, 4))

    def test_fex_uses_windows_pid(self):
        with patch.object(xr.subprocess, "check_output", return_value="gamePid=444 visible=1 dialogs=0\n"), \
             patch.object(xr.fex_profile_device, "snapshot", return_value=(b"", {"exec_pages": {"partial": 0}})) as snap:
            xr.verify_fex_profile("oryon-recycle")
            snap.assert_called_once_with(["adb"], 444, "oryon-recycle")

    def test_stale_fex_file_blocks_launch(self):
        with patch.object(xr.window_fex, "check_build") as check, \
             patch.object(xr.window_fex, "require_new_profile", side_effect=RuntimeError), \
             patch.object(xr.steam, "install") as install:
            with self.assertRaises(RuntimeError):
                xr.game(Mock(), webview=True, fex_mode="oryon-recycle")
            check.assert_called_once_with("oryon-recycle")
            install.assert_not_called()

    def test_preload(self):
        p = Mock()
        p.private.return_value = "/data/user/0/com.winlator.cmod"
        p.shell.return_value = "package:/data/app/test/base.apk"
        libs = xr.environment(p)["LD_PRELOAD"].split(":")
        self.assertEqual(libs[-2], "/data/app/test/lib/arm64/libmap_merge_shim.so")
        self.assertTrue(libs[-1].endswith("/libstratos_turnip_ahb.so"))

    def test_evshim_fast_read_replaces_one_library(self):
        p = Mock(base="files/stratos-xr")
        p.private.return_value = "/test"
        p.shell.return_value = "package:/data/app/test/base.apk"
        before = xr.environment(p)
        trial = before.copy()
        self.assertFalse(xr.parse_args(["--game-webview", "--10x"]).evshim_fast_read)
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            xr.parse_args(["--evshim-fast-read"])
        with patch.object(xr.window_fex, "stage") as stage, \
             patch("pathlib.Path.read_bytes", return_value=b"probe"):
            with self.assertRaises(ValueError):
                xr.stage_fast_read(p, trial)
            stage.assert_not_called()
            with patch.object(xr, "EVSHIM_FAST_SHA", xr.hashlib.sha256(b"probe").hexdigest()):
                xr.stage_fast_read(p, trial)
                with self.assertRaises(ValueError):
                    xr.stage_fast_read(p, trial)
                with self.assertRaises(ValueError):
                    xr.stage_fast_read(p, {"LD_PRELOAD": before["LD_PRELOAD"] + ":" + before["LD_PRELOAD"]})
            stage.assert_called_once_with("files/stratos-xr/vr/direct/libstratos_evread.so", b"probe")
        expected = before["LD_PRELOAD"].replace("/files/imagefs/usr/lib/libevshim.so",
                                                "/files/stratos-xr/vr/direct/libstratos_evread.so")
        self.assertEqual(trial, {**before, "LD_PRELOAD": expected})

    def test_vfs_preload(self):
        p = Mock(base="files/stratos-xr")
        env = {"LD_PRELOAD": "libmap_merge_shim.so:ahb.so"}
        with patch.object(xr.Path, "read_bytes", return_value=b"test"), patch.object(
                xr, "VFS_SHA256", xr.hashlib.sha256(b"test").hexdigest()):
            p.private.side_effect = ["", xr.VFS_SHA256, "/data/user/0/com.winlator.cmod"]
            xr.stage_vfs(p, env)
        self.assertEqual(env["STRATOS_VFS_CACHE"], "1")
        self.assertEqual(env["LD_PRELOAD"], "libmap_merge_shim.so:ahb.so:"
                         "/data/user/0/com.winlator.cmod/files/stratos-xr/vr/direct/libstratos_vfs_cache.so")

    def test_vfs_rejects_unverified_library(self):
        p = Mock()
        with patch.object(xr.Path, "read_bytes", return_value=b"unknown"), self.assertRaises(ValueError):
            xr.stage_vfs(p, {})
        p.put.assert_not_called()

    def test_probes(self):
        for name in ("net", "html"):
            packet = xr.vr.packet(name)
            self.assertLessEqual(len(packet), 64)
            self.assertTrue(packet.endswith(b"Probe.exe"))
            self.assertNotIn(b"2537590", packet)

    def test_game_guard(self):
        with patch.object(xr.vr, "verify_track2_artifacts"), patch.object(
                xr.vr, "device", side_effect=RuntimeError) as device, patch.object(xr.steam, "install") as install:
            with self.assertRaises(RuntimeError):
                xr.game(Mock())
            self.assertIn(".verified-stratos", device.call_args.args[0])
            self.assertIn("ActiveRuntime", device.call_args.args[0])
            install.assert_not_called()

    @patch.object(xr.time, "sleep")
    def test_wait_for_game(self, sleep):
        with patch.object(xr.vr, "device", side_effect=["", "ready\n", ""]) as device:
            xr.wait_game()
            sleep.assert_called_once_with(1)
            self.assertIn("dxgi.maxDeviceMemory=4096", device.call_args_list[0].args[0])
            device.assert_called_with(xr.vr.MAP)

    @patch.object(xr.time, "sleep")
    def test_activity_without_title(self, sleep):
        with patch.object(xr.vr, "device", return_value=""):
            with self.assertRaises(SystemExit):
                xr.wait_game()

    @patch.object(xr.subprocess, "check_output", return_value="1000")
    @patch.object(xr.time, "sleep")
    def test_swapchain_guard(self, sleep, boot):
        for status in ("", "ended"):
            with patch.object(xr.vr, "device", return_value=status):
                with self.assertRaises(SystemExit):
                    xr.wait_swapchain(1)
        with patch.object(xr.vr, "device", return_value="graphics") as device:
            xr.wait_swapchain(1)
            self.assertIn('stat -c %Y', device.call_args.args[0])

    def test_webview_requires_known_original(self):
        p = Mock()
        p.base = "files/user/stratos-xr"
        p.private.return_value = "bad  ValveAPI.dll"
        data = bytes(64) + b"Wine builtin DLL\0"
        with patch.object(xr.vr, "device"), patch("pathlib.Path.read_bytes", return_value=data):
            with self.assertRaisesRegex(ValueError, "Unrecognized"):
                xr.webview_environment(p, {})
            p.put.assert_not_called()

    def test_webview_only_uses_private_directory(self):
        p = Mock()
        p.base = "files/user/stratos-xr"
        data = bytes(64) + b"Wine builtin DLL\0"
        p.private.side_effect = ["71b391fe9f3e2006cbc81a5c75eef3eb4186012deabfdb2c8b7e8d4850ecf640",
                                 xr.hashlib.sha256(data).hexdigest(), "/private"]
        env = {"WINEDLLOVERRIDES": "stratos_xr=b"}
        with patch.object(xr.vr, "device"), patch("pathlib.Path.read_bytes", return_value=data):
            xr.webview_environment(p, env)
        p.put.assert_any_call("files/user/stratos-xr/vr/direct/client/surface.pending", data)
        self.assertEqual(env["WINEDLLPATH"], "/private/files/user/stratos-xr/vr/direct/client")
        self.assertEqual(env["WINEDLLOVERRIDES"], "stratos_xr=b")

    @patch.object(xr.time, "sleep")
    def test_webview_stage_order(self, sleep):
        with patch.object(xr.vr, "device", side_effect=["", "active"]) as device:
            xr.activate_webview()
            cmd = device.call_args.args[0]
            self.assertLess(cmd.index("Steam_BLoggedOn=1"), cmd.index("mv surface.pending"))
            sleep.assert_called_once()
        with patch.object(xr.vr, "device", return_value="stopped"):
            with self.assertRaises(SystemExit):
                xr.activate_webview()

    def test_environment_10x_options(self):
        p = Mock()
        p.private.return_value = "/data/user/0/com.winlator.cmod"
        p.shell.return_value = "package:/data/app/test/base.apk"
        env = xr.environment(
            p,
            spirv_cache=True,
            tso_mode="no-vec-tso",
            jsc_baseline=True,
            uma_clamp=(2560, 2560),
            quiet_logs=True,
            sleep_mirror=True,
            triple_ring=True,
        )
        self.assertIn("VK_EXT_shader_module_identifier", env["VKD3D_DISABLE_EXTENSIONS"])
        self.assertEqual(env["VKD3D_SHADER_CACHE_PATH"], r"C:\stratos-xr\vkd3d-spirv")
        self.assertEqual(env["DXVK_CONFIG"], "dxgi.maxDeviceMemory=2560;dxgi.maxSharedMemory=2560")
        self.assertEqual(env["FEX_TSOENABLED"], "1")
        self.assertEqual(env["FEX_VECTORTSOENABLED"], "0")
        self.assertEqual(env["FEX_MEMCPYSETTSOENABLED"], "0")
        self.assertEqual(env["JSC_useJIT"], "true")
        self.assertEqual(env["JSC_useDFGJIT"], "false")
        self.assertEqual(env["JSC_useFTLJIT"], "false")
        self.assertEqual(env["VKD3D_DEBUG"], "err")
        self.assertEqual(env["DXVK_LOG_LEVEL"], "none")
        self.assertEqual(env["WINEDEBUG"], "-all")
        self.assertEqual(env["STRATOS_XR_SLEEP_MIRROR"], "1")
        self.assertEqual(env["STRATOS_XR_TRIPLE_RING"], "1")

        relaxed = xr.environment(p, tso_mode="relaxed")
        self.assertEqual(relaxed["FEX_TSOENABLED"], "0")
        self.assertEqual(relaxed["FEX_VOLATILEMETADATA"], "1")
        with self.assertRaises(ValueError):
            xr.environment(p, uma_clamp=(512, 2560))

    def test_apply_desktop_env_deduplicates_deterministically(self):
        desktop = (
            "[Desktop Entry]\n"
            "Name=StratosSteam\n"
            "envVars=DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120 "
            "FEX_TSOENABLED=1 FEX_VECTORTSOENABLED=1 JSC_useJIT=false FEX_TSOENABLED=1\n"
        )
        overrides = {
            "DXVK_CONFIG": "dxgi.maxDeviceMemory=2560;dxgi.maxSharedMemory=2560",
            "FEX_TSOENABLED": "1",
            "FEX_VECTORTSOENABLED": "0",
            "JSC_useJIT": "true",
            "VKD3D_SHADER_CACHE_PATH": r"C:\stratos-xr\vkd3d-spirv",
        }
        keys = ("DXVK_CONFIG", "FEX_TSOENABLED", "FEX_VECTORTSOENABLED", "JSC_useJIT", "VKD3D_SHADER_CACHE_PATH")
        once = xr.apply_desktop_env(desktop, overrides, keys)
        twice = xr.apply_desktop_env(once, overrides, keys)
        self.assertEqual(once, twice)
        env_line = [l for l in once.splitlines() if l.startswith("envVars=")][0]
        tokens = env_line[len("envVars="):].split()
        names = [t.partition("=")[0] for t in tokens]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("DXVK_CONFIG=dxgi.maxDeviceMemory=2560;dxgi.maxSharedMemory=2560", tokens)
        self.assertIn("FEX_VECTORTSOENABLED=0", tokens)
        self.assertIn("JSC_useJIT=true", tokens)
        self.assertIn(r"VKD3D_SHADER_CACHE_PATH=C:\stratos-xr\vkd3d-spirv", tokens)

    def test_parse_args_arm64ec_zlib_only(self):
        args = xr.parse_args(["--game-webview", "--arm64ec-zlib-only"])
        self.assertTrue(args.arm64ec_zlib_only)
        self.assertFalse(args.arm64ec_middleware)
        for argv in (["--arm64ec-zlib-only"],
                     ["--game-webview", "--arm64ec-zlib-only", "--arm64ec-middleware"]):
            with self.subTest(argv=argv), patch("sys.stderr"), self.assertRaises(SystemExit):
                xr.parse_args(argv)
        with self.assertRaisesRegex(ValueError, "at most one ARM64EC middleware"):
            xr.game(Mock(), arm64ec_middleware=True, arm64ec_zlib_only=True)

    def test_stage_arm64ec_zlib_only_isolates_residue(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            mw = root / "build/middleware-arm64ec"
            mw.mkdir(parents=True)
            blob = bytes(64) + b"Wine builtin DLL\0"
            digest = hashlib.sha256(blob).hexdigest()
            (mw / "zlib.dll").write_bytes(blob)
            (mw / "sha256.txt").write_text(f"{digest}  zlib.dll\n")
            p = Mock(id=4, home="files/imagefs/home/xuser-4")
            home = root / p.home
            home.mkdir(parents=True)
            (home / ".stratos-ui-test").touch()
            old = home / ".wine/drive_c/stratos-xr/vr/direct/middleware/aarch64-windows"
            old.mkdir(parents=True)
            stub = old / "GFSDK_Aftermath_Lib.x64.dll"
            stub.touch()
            p.private.side_effect = lambda cmd: subprocess.check_output(
                ["sh", "-ec", cmd], cwd=work, text=True,
            ).strip()
            p.put.side_effect = lambda path, data: (root / path).write_bytes(data)
            overrides = {"WINEDLLOVERRIDES": "stratos_xr=b", "WINEDLLPATH": "/other/private"}
            directory = home / "direct-zlib-only"
            arch = directory / "aarch64-windows"
            with patch.object(xr.vr, "ROOT", root):
                xr.stage_arm64ec_zlib_only(p, overrides)
                p.put.assert_called_once_with(f"{p.home}/direct-zlib-only/aarch64-windows/zlib.dll", blob)
                self.assertEqual(list(arch.iterdir()), [arch / "zlib.dll"])
                self.assertEqual(overrides["WINEDLLPATH"], f"/other/private:{directory}")
                self.assertEqual(overrides["WINEDLLOVERRIDES"], "stratos_xr=b;zlib=b,n")
                self.assertTrue(stub.is_file())

                (arch / ".leftover").touch()
                p.put.reset_mock()
                untouched = {"WINEDLLOVERRIDES": "stratos_xr=b"}
                with self.assertRaises(subprocess.CalledProcessError):
                    xr.stage_arm64ec_zlib_only(p, untouched)
                p.put.assert_not_called()
                self.assertEqual(untouched, {"WINEDLLOVERRIDES": "stratos_xr=b"})

    def test_parse_args_10x_preset(self):
        args = xr.parse_args(["--game-webview", "--10x"])
        self.assertIsNone(args.dxgi_fps_limit)
        self.assertFalse(args.spirv_cache)
        self.assertFalse(args.vfs_cache)
        self.assertFalse(args.boot_video_freeze)
        self.assertFalse(args.arm64ec_middleware)
        self.assertFalse(args.arm64ec_zlib_only)
        self.assertTrue(args.sleep_2d_mirror)
        self.assertTrue(args.triple_ring)
        self.assertIsNone(args.uma_clamp)
        self.assertEqual(args.tso_mode, "strict")
        self.assertIsNone(args.fex_mode)
        self.assertFalse(args.jsc_baseline)

    @patch.object(xr.window_fex, "stage")
    def test_game_block_limit_is_scoped(self, stage):
        entry = "envVars=FEX_MAXINST=500 FEX_MULTIBLOCK=1 FEX_TSOENABLED=1\n"
        self.assertIsNone(xr.parse_args(["--game-webview", "--10x"]).fex_max_inst)
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            xr.parse_args(["--game-webview", "--fex-max-inst", "128"])
        for limit in (128, 500):
            args = xr.parse_args(["--game-webview", "--fex-mode", "oryon-10x", "--fex-max-inst", str(limit)])
            result = xr.game_block_limit(entry, args.fex_max_inst)
            self.assertNotIn("FEX_MAXINST=", result)
            self.assertIn(f"FEX_APP_CONFIG=C:/stratos-xr/direct-block-{limit}.json", result)
            self.assertIn("FEX_MULTIBLOCK=1 FEX_TSOENABLED=1", result)
            self.assertEqual(xr.json.loads(stage.call_args.args[1]), {
                "Config": {"MaxInst": "500"},
                "AppOverrides": {"FlightSimulator2024.exe": {"MaxInst": str(limit)}}})
        for bad in (result, entry.replace("500", "128"), entry.rstrip() + " FEX_APP_CONFIG=unknown"):
            with self.assertRaises(ValueError):
                xr.game_block_limit(bad, 128)
        with self.assertRaises(ValueError):
            xr.game_block_limit(entry, 1)
        self.assertEqual(stage.call_count, 2)
        p = Mock()
        p.private.return_value = result.strip()
        xr.restore_experiment(p, "shortcut", result, entry)
        p.put.assert_called_once_with("shortcut", entry.encode())
        p.private.return_value = "different"
        with self.assertRaises(ValueError):
            xr.restore_experiment(p, "shortcut", result, entry)
        self.assertEqual(p.put.call_count, 1)

    def test_dxgi_limit_is_opt_in_and_game_only(self):
        p = Mock()
        p.private.return_value = "/data/user/0/com.winlator.cmod"
        p.shell.return_value = "package:/data/app/test/base.apk"
        default = xr.environment(p)
        self.assertNotIn("VKD3D_FRAME_RATE", default)
        args = xr.parse_args(["--game-webview", "--10x", "--dxgi-fps-limit", "12"])
        limited = xr.environment(p, dxgi_fps_limit=args.dxgi_fps_limit)
        self.assertEqual(limited, {**default, "VKD3D_FRAME_RATE": "12"})
        with self.assertRaises(ValueError):
            xr.environment(p, dxgi_fps_limit=0)
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            xr.parse_args(["--dxgi-fps-limit", "12"])

    @patch.object(xr.time, "sleep")
    def test_wait_for_game_custom_uma_clamp(self, sleep):
        with patch.object(xr.vr, "device", return_value="ready\n") as device:
            xr.wait_game(expected_dxgi=(2560, 2560))
            self.assertIn("dxgi.maxDeviceMemory=2560;dxgi.maxSharedMemory=2560", device.call_args_list[0].args[0])

    def test_game_checks_requested_frame_rate_in_process(self):
        with patch.object(xr.vr, "device", return_value="ready\n") as device:
            xr.wait_game(expected_fps=12)
            self.assertIn("grep -Fxq 'VKD3D_FRAME_RATE=12'", device.call_args_list[0].args[0])
            device.reset_mock()
            xr.wait_game()
            self.assertNotIn("VKD3D_FRAME_RATE", device.call_args_list[0].args[0])

    def test_prime_probe_is_game_only_and_opt_in(self):
        self.assertFalse(xr.parse_args(["--game-webview", "--10x"]).boot_prime)
        self.assertTrue(xr.parse_args(["--game-webview", "--boot-prime"]).boot_prime)
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            xr.parse_args(["--boot-prime"])

    def test_prime_probe_requires_consumption_and_same_game(self):
        game = xr.pico_boot.Identity(123, 5000, 100, "27379955")
        other = xr.pico_boot.Identity(123, 5500, 100, "27379955")
        with patch.object(xr.pico_boot, "read_identity", return_value=game) as read, \
             patch.object(xr.vr, "device", return_value="consumed\n") as device:
            xr.probe_boot_prime()
            self.assertIn('echo 123 > "$f.$$"', device.call_args.args[0])
            self.assertNotIn("taskset", device.call_args.args[0])
            device.return_value = "timeout"
            with self.assertRaises(SystemExit):
                xr.probe_boot_prime()
            device.return_value = "consumed"
            read.side_effect = [game, other]
            with self.assertRaises(SystemExit):
                xr.probe_boot_prime()

    @patch.object(xr.window_fex, "private")
    @patch.object(xr.window_fex, "stage")
    def test_game_fast_boot_config_is_scoped(self, stage, priv):
        entry = (
            "envVars=FEX_TSOENABLED=1 FEX_VECTORTSOENABLED=1 FEX_MEMCPYSETTSOENABLED=1 "
            "FEX_HALFBARRIERTSOENABLED=0 FEX_DISKCACHE=0 FEX_MAXINST=500 FEX_MULTIBLOCK=1 DXVK_LOG_LEVEL=none\n"
        )
        args = xr.parse_args([
            "--game-webview", "--fex-mode", "oryon-vol", "--fex-fast-boot",
            "--fex-volatile-meta", "--jsc-baseline", "--jsc-regexp", "--mf-pool",
        ])
        self.assertTrue(args.fex_fast_boot)
        self.assertEqual(args.fex_game_tso, "strict")
        self.assertFalse(args.fex_disk_cache)
        self.assertTrue(args.fex_volatile_meta)
        self.assertTrue(args.jsc_regexp)
        self.assertTrue(args.mf_pool)
        out, fname = xr.game_fast_boot_config(
            entry,
            game_tso=args.fex_game_tso,
            disk_cache=args.fex_disk_cache,
            volatile_meta=xr.DEFAULT_VOLATILE_META,
        )
        self.assertIn(f"FEX_APP_CONFIG=C:/stratos-xr/{fname}", out)
        self.assertIn("FEX_DISKCACHE=0", out)
        for stripped in ("FEX_TSOENABLED=", "FEX_MAXINST=", "FEX_MULTIBLOCK="):
            self.assertNotIn(stripped, out)
        self.assertIn("DXVK_LOG_LEVEL=none", out)
        cfg = xr.json.loads(stage.call_args.args[1])
        self.assertEqual(cfg["Config"]["TSOEnabled"], "1")
        self.assertEqual(cfg["Config"]["DiskCache"], "0")
        game_cfg = cfg["AppOverrides"]["FlightSimulator2024.exe"]
        self.assertEqual(game_cfg["TSOEnabled"], "1")
        self.assertEqual(game_cfg["VectorTSOEnabled"], "1")
        self.assertEqual(game_cfg["DisableL2Cache"], "0")
        self.assertEqual(game_cfg["DynamicL1Cache"], "0")
        self.assertEqual(game_cfg["DiskCache"], "0")
        self.assertEqual(game_cfg["ExtendedVolatileMetadata"], xr.DEFAULT_VOLATILE_META)

        # Explicit --fex-game-tso half / off and --fex-disk-cache remain opt-in
        half_args = xr.parse_args([
            "--game-webview", "--fex-mode", "oryon-10x", "--fex-fast-boot",
            "--fex-game-tso", "half", "--fex-disk-cache",
        ])
        self.assertEqual(half_args.fex_game_tso, "half")
        self.assertTrue(half_args.fex_disk_cache)
        out_half, _ = xr.game_fast_boot_config(entry, game_tso="half", disk_cache=True)
        self.assertNotIn("FEX_DISKCACHE=", out_half)
        half_cfg = xr.json.loads(stage.call_args.args[1])["AppOverrides"]["FlightSimulator2024.exe"]
        self.assertEqual(half_cfg["TSOEnabled"], "1")
        self.assertEqual(half_cfg["VectorTSOEnabled"], "0")
        self.assertEqual(half_cfg["HalfBarrierTSOEnabled"], "1")
        self.assertEqual(half_cfg["DiskCache"], "1")
        self.assertEqual(half_cfg["DiskCacheFileMapping"], "1")

        with patch("sys.stderr"), self.assertRaises(SystemExit):
            xr.parse_args(["--game-webview", "--fex-mode", "oryon-10x", "--fex-fast-boot", "--fex-volatile-meta"])
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            xr.parse_args(["--game-webview", "--fex-mode", "oryon-10x", "--boot-video-freeze", "--mf-pool"])
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            xr.parse_args(["--game-webview", "--fex-mode", "oryon-10x", "--jsc-regexp"])
