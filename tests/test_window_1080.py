from pathlib import Path
import subprocess
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import window_1080 as window
from scripts import window_fex as fex


GRAPHICS = (b"{Graphics\r\n"
            b"    Preset Custom\r\n"
            b"    {Terrain\r\n"
            b"        LoDFactor 1.450000\r\n"
            b"    }\r\n"
            b"    {Texture\r\n"
            b"        Quality High\r\n"
            b"    }\r\n"
            b"}\r\n"
            b"{VideoVR\r\n"
            b"    Resolution 1280 720\r\n"
            b"    FrameGeneration AMD_FSR3\r\n"
            b"    PrimaryScaling 0.650000\r\n"
            b"}\r\n"
            b"{GraphicsVR\r\n"
            b"    Preset Medium\r\n"
            b"    {Terrain\r\n"
            b"        LoDFactor 0.850000\r\n"
            b"    }\r\n"
            b"}\r\n")

ORIGINAL = (b"Version 66\r\n"
            b"{Video\r\n"
            b"    Resolution 1280 720\r\n"
            b"    FullScreenResolution 1280 720\r\n"
            b"    FullscreenBorderless 0\r\n"
            b"    AntiAliasing TAA\r\n"
            b"    PrimaryScaling 0.650000\r\n"
            b"\tSecondaryScaling\t0.900000  \r\n"
            b"    DynamicSettings 1\r\n"
            b"    FrameGeneration AMD_FSR3\r\n"
            b"    FrameLimiter 45\r\n"
            b"    VSync 1\r\n"
            b"    HDR10 1\r\n"
            b"}\r\n") + GRAPHICS

NATIVE = (b"Version 66\r\n"
          b"{Video\r\n"
          b"    Resolution 1920 1080\r\n"
          b"    FullScreenResolution 1920 1080\r\n"
          b"    FullscreenBorderless 1\r\n"
          b"    AntiAliasing TAA\r\n"
          b"    PrimaryScaling 1.000000\r\n"
          b"\tSecondaryScaling\t1.000000  \r\n"
          b"    DynamicSettings 0\r\n"
          b"    FrameGeneration NONE\r\n"
          b"    FrameLimiter 0\r\n"
          b"    VSync 1\r\n"
          b"    HDR10 1\r\n"
          b"}\r\n") + GRAPHICS

DESKTOP = (b"[Desktop Entry]\n"
           b"Exec=wine StratosUITest.exe\n"
           b"screenSize=1280x720\n"
           b"envVars=DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120 "
           b"FEX_APP_CONFIG=C:/stratos-xr/fex-view.json "
           b"LD_PRELOAD=libmap_merge_shim.so:libstratos_pages.so\n"
           b"container_id=4\n"
           b"stratosWindow=1\n"
           b"mapMergeShim=1\n")

NATIVE_DESKTOP = DESKTOP.replace(b"screenSize=1280x720", b"screenSize=1920x1080").replace(
    b"libstratos_pages.so\n", b"libstratos_pages.so VKD3D_WINDOW_PRESENT=1\n")


class Window1080ConfigTest(unittest.TestCase):
    def test_profile_only_changes_eight_2d_video_values(self):
        self.assertEqual(window.profile(ORIGINAL), NATIVE)
        self.assertEqual(window.profile(NATIVE), NATIVE)

    def test_reject_unknown_incomplete_and_conflicting_profiles(self):
        for data in (ORIGINAL.replace(b"Version 66", b"Version 65"),
                     ORIGINAL.replace(b"    PrimaryScaling 0.650000\r\n", b"", 1),
                     ORIGINAL.replace(b"    AntiAliasing TAA", b"    AntiAliasing DLSS"),
                     ORIGINAL.replace(b"    FrameLimiter 45", b"    FrameLimiter 45\r\n    FrameLimiter 30")):
            with self.subTest(config=data), self.assertRaises(ValueError):
                window.profile(data)

    def test_shortcut_preserves_isolation_and_uma_clamp(self):
        self.assertEqual(window.shortcut(DESKTOP), NATIVE_DESKTOP)
        for missing in (b"screenSize=1280x720", b"container_id=4", b"stratosWindow=1", b"mapMergeShim=1",
                        b"dxgi.maxDeviceMemory=4096", b"dxgi.maxSharedMemory=5120", b"fex-view.json",
                        b"libmap_merge_shim.so", b"libstratos_pages.so", b"StratosUITest.exe"):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                window.shortcut(DESKTOP.replace(missing, b""))

    def test_reject_conflicting_shortcut_resolution(self):
        for setting in (b"screenSize=1024x768", b"  screenSize=1024x768", b"\tmapMergeShim=0"):
            with self.subTest(setting=setting), self.assertRaises(ValueError):
                window.shortcut(DESKTOP + setting + b"\n")

    def test_reject_implicit_measurement_flags(self):
        for key in (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE", b"VKD3D_WINDOW_PRESENT",
                    b"VKD3D_WINDOW_BLIT_TIMING", b"vkd3d_window_present", b"VKD3D_WINDOW_ALLOC_STATS",
                    b"vkd3d_window_alloc_stats", b"VKD3D_WINDOW_GPU_QUEUE", b"vkd3d_window_gpu_queue"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                window.shortcut(DESKTOP.replace(b"envVars=", b"envVars=" + key + b"=1 "))

    def test_fex_collect_needs_one_full_explicit_mode(self):
        for args, message in (
            (("launch", "--fex-collec", "exit"), "full option name once"),
            (("probe", "--boot-30hz"), "once with launch"),
            (("install", "--boot-30hz"), "once with launch"),
            (("launch", "--boot-30hz", "--boot-30hz"), "once with launch"),
            (("probe", "--fex-private-exec"), "with install or launch"),
            (("launch", "--fex-private-exec", "--fex-private-exec"), "full option name once"),
            (("install", "--fex-profile-causes", "--fex-private-exec"), "not allowed"),
            (("probe", "--fex-profile-causes"), "with install or launch"),
            (("launch", "--fex-profile-causes", "--fex-profile-causes"), "full option name once"),
            (("install", "--fex-profile-stats", "--fex-profile-causes"), "not allowed"),
            (("probe", "--fex-profile-stats"), "with install or launch"),
            (("launch", "--fex-profile-stats", "--fex-profile-stats"), "full option name once"),
            (("launch", "--fex-profile-stats", "--core-lto"), "not allowed"),
            (("install", "--fex-profile-stats", "--fex-lifetime"), "not allowed"),
            (("probe", "--core-lto"), "with install or launch"),
            (("launch", "--core-lto", "--core-lto"), "full option name once"),
            (("launch", "--core-lto", "--fex-lifetime"), "not allowed"),
            (("launch", "--core-lto", "--fex-collect", "exit"), "not allowed"),
            (("launch", "--fex-collect=exit", "--fex-collect", "control"), "full option name once"),
            (("restore", "--fex-collect", "control"), "with install or launch"),
            (("probe", "--fex-collect", "exit"), "with install or launch"),
            (("launch", "--fex-collect", "on"), "invalid choice"),
            (("launch", "--fex-collect", "exit", "--fex-lifetime"), "not allowed"),
        ):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-B", window.__file__, *args],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)

    def test_allocation_stats_shortcut_is_a_paced_wsi_opt_in(self):
        for eol in (b"\n", b"\r\n"):
            source = DESKTOP.replace(b"\n", eol)
            baseline = window.shortcut(source, pace=True, wsi=True)
            expected = baseline.replace(b"VKD3D_WINDOW_PACE=1" + eol,
                                        b"VKD3D_WINDOW_PACE=1 VKD3D_WINDOW_ALLOC_STATS=1" + eol)
            self.assertEqual(window.shortcut(source, pace=True, wsi=True, alloc_stats=True), expected)
            self.assertNotIn(window.ALLOC_STATS_MARKER, baseline)
        for flags in ({}, {"pace": True}, {"wsi": True}):
            with self.subTest(flags=flags), self.assertRaisesRegex(ValueError, "requires --pace --wsi"):
                window.shortcut(DESKTOP, alloc_stats=True, **flags)

    def test_allocation_stats_cli_requires_complete_install_or_launch(self):
        for args in (("install",), ("launch", "--pace"), ("install", "--wsi"),
                     ("launch", "--pace", "--control"), ("restore", "--pace", "--wsi"),
                     ("probe", "--pace", "--wsi")):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-B", window.__file__, *args, "--alloc-stats"],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--alloc-stats requires install or launch with --pace --wsi", result.stderr)

    def test_gpu_queue_shortcut_only_adds_its_opt_in(self):
        for eol in (b"\n", b"\r\n"):
            source = DESKTOP.replace(b"\n", eol)
            paced = window.shortcut(source, pace=True, wsi=True)
            expected = paced.replace(b"VKD3D_WINDOW_PACE=1" + eol,
                                     b"VKD3D_WINDOW_PACE=1 VKD3D_WINDOW_GPU_QUEUE=1" + eol)
            self.assertEqual(window.shortcut(source, pace=True, wsi=True, gpu_queue=True), expected)

    def test_scratch_stats_cli_requires_full_ordinary_allocation_options(self):
        options = ("--alloc-stats", "--pace", "--wsi")
        cases = [
            (("restore", *options, "--scratch-stats"), "only applies"),
            (("probe", *options, "--scratch-stats"), "only applies"),
            (("install", "--pace", "--wsi", "--scratch-stats"), "requires --alloc-stats --pace --wsi"),
            (("launch", "--alloc-stats", "--wsi", "--scratch-stats"), "requires --alloc-stats --pace --wsi"),
            (("launch", "--alloc-stats", "--pace", "--scratch-stats"), "requires --alloc-stats --pace --wsi"),
            (("launch", "--alloc-stats", "--pace", "--control", "--scratch-stats"), "conflicts with --control"),
        ]
        for option in ("--extend-pace", "--tail-pace", "--gpu-queue", "--four-images", "--blit-timing",
                       "--turnip-profiled", "--turnip-prefer-sysmem", "--sync-normal"):
            cases.append((("launch", *options, "--scratch-stats", option), "conflicts with " + option))
        for args in (("--alloc-st", "--pace", "--wsi", "--scratch-stats"),
                     ("--alloc-stats", "--pac", "--wsi", "--scratch-stats"),
                     ("--alloc-stats", "--pace", "--ws", "--scratch-stats"),
                     (*options, "--scratch-st")):
            cases.append((("launch", *args), "unrecognized arguments"))
        for args, message in cases:
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-B", window.__file__, *args],
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)

    def test_cmdpool_trim_cli_rejects_incomplete_and_combined_experiments(self):
        baseline = ("--scratch-stats", "--alloc-stats", "--pace", "--wsi")
        cases = [
            (("launch", *baseline[1:], "--cmdpool-trim=control"), "requires --scratch-stats"),
            (("install", *baseline[:-1], "--cmdpool-trim", "trim"), "requires --alloc-stats --pace --wsi"),
            (("restore", *baseline, "--cmdpool-trim=control"), "with install or launch"),
            (("launch", *baseline, "--cmdpool-tri", "control"), "unrecognized arguments"),
            (("launch", *baseline, "--cmdpool-trim=control", "--cmdpool-trim", "trim"), "full option name once"),
            (("launch", *baseline, "--cmdpool-trim=1"), "invalid choice"),
        ]
        for flags in (("--fex-collect", "exit"), ("--helper-mib", "32"), ("--cache-stats",), ("--link-stats",),
                      ("--l1-layout",), ("--tail-pace",), ("--four-images",), ("--gpu-queue",),
                      ("--turnip-profiled",), ("--memory-trace",)):
            cases.append((("launch", *baseline, "--cmdpool-trim=trim", *flags), "conflicts with " + flags[0]))
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable, "-B", window.__file__, *arguments], capture_output=True,
                                        text=True, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)

    def test_texture_shadow_requires_full_lifetime_scratch_profile(self):
        base = ("--scratch-stats", "--alloc-stats", "--pace", "--wsi")
        cases = (
            (("launch", *base, "--texture-shadow"), "requires --fex-lifetime"),
            (("launch", *base[1:], "--fex-lifetime", "--texture-shadow"), "requires --scratch-stats"),
            (("install", *base[:-1], "--fex-lifetime", "--texture-shadow"), "requires --alloc-stats --pace --wsi"),
            (("launch", *base, "--fex-lifetime", "--texture-sh"), "unrecognized arguments"),
            (("restore", *base, "--fex-lifetime", "--texture-shadow"), "with install or launch"),
            (("launch", *base, "--fex-lifetime", "--texture-shadow", "--texture-shadow"), "full option name once"),
            (("launch", *base, "--fex-collect=exit", "--texture-shadow"), "conflicts with --fex-collect"),
            (("launch", *base, "--fex-lifetime", "--cmdpool-trim=control", "--texture-shadow"), "conflicts with --cmdpool-trim"),
            (("launch", *base, "--fex-lifetime", "--gpu-queue", "--texture-shadow"), "conflicts with --gpu-queue"),
            (("launch", *base, "--fex-lifetime", "--heap-sample", "--texture-shadow"), "conflicts with --heap-sample"),
        )
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable, "-B", window.__file__, *arguments], capture_output=True,
                                        text=True, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)

    def test_gpu_queue_cli_requires_opt_in_and_rejects_conflicts(self):
        for args, expected in (
                (("install",), "--gpu-queue requires --pace --wsi"),
                (("launch", "--pace"), "--gpu-queue requires --pace --wsi"),
                (("launch", "--wsi"), "--gpu-queue requires --pace --wsi"),
                (("restore", "--pace", "--wsi"), "--gpu-queue only applies to install and launch"),
                (("probe", "--pace", "--wsi"), "--gpu-queue only applies to install and launch"),
                (("launch", "--pace", "--control"), "--gpu-queue conflicts with --control"),
                *((("launch", "--pace", "--wsi", flag), "--gpu-queue conflicts with " + flag)
                  for flag in ("--alloc-stats", "--blit-timing", "--four-images", "--turnip-profiled"))):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-B", window.__file__, *args, "--gpu-queue"],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn(expected, result.stderr)
        for args in (("--gpu-q", "--pace", "--wsi"), ("--gpu-queue", "--pac", "--wsi"),
                     ("--gpu-queue", "--pace", "--ws")):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-B", window.__file__, "install", *args],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("requires the full option names --gpu-queue --pace --wsi", result.stderr)

    def test_prefer_sysmem_cli_is_launch_only_and_rejects_conflicts(self):
        for action in ("install", "restore", "probe"):
            with self.subTest(action=action):
                result = subprocess.run([sys.executable, "-B", window.__file__, action, "--turnip-prefer-sysmem"],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--turnip-prefer-sysmem only applies to launch", result.stderr)
        for flag, kwarg in (("--turnip-profiled", "profiled"), ("--gpu-queue", "gpu_queue"), ("--alloc-stats", "alloc_stats")):
            with self.subTest(flag=flag), patch.object(window, "private") as private:
                result = subprocess.run([sys.executable, "-B", window.__file__, "launch", "--pace", "--wsi",
                                         flag, "--turnip-prefer-sysmem"], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--turnip-prefer-sysmem conflicts with " + flag, result.stderr)
                flags = {kwarg: True, "prefer_sysmem": True, "pace": True, "wsi": True}
                with self.assertRaisesRegex(ValueError, "conflicts with " + flag):
                    window.launch(**flags)
                with self.assertRaisesRegex(ValueError, "conflicts with " + flag):
                    window.shortcut(DESKTOP, **flags)
                private.assert_not_called()

    def test_four_images_adds_only_its_environment_setting(self):
        for eol in (b"\n", b"\r\n"):
            source = DESKTOP.replace(b"\n", eol)
            baseline = window.shortcut(source, wsi=True, pace=True)
            expected = baseline.replace(b"VKD3D_WINDOW_PACE=1" + eol,
                                        b"VKD3D_WINDOW_PACE=1 VKD3D_SWAPCHAIN_IMAGES=4" + eol)
            self.assertEqual(window.shortcut(source, wsi=True, pace=True, four_images=True), expected)
            self.assertNotIn(b"VKD3D_SWAPCHAIN_IMAGES", baseline)

    def test_reject_conflicting_shortcut_environment(self):
        for fields in (b"VKD3D_SWAPCHAIN_IMAGES=3 ", b"vkd3d_swapchain_images=4 ",
                       b"VKD3D_SWAPCHAIN_IMAGES= ", b"VKD3D_SWAPCHAIN_IMAGES=4 VKD3D_SWAPCHAIN_IMAGES=4 ",
                       b"dxvk_config=other ", b"VKD3D_SWAPCHAIN_IMAGES "):
            invalid = DESKTOP.replace(b"envVars=", b"envVars=" + fields)
            for four_images in (False, True):
                with self.subTest(fields=fields, four_images=four_images), self.assertRaises(ValueError):
                    window.shortcut(invalid, four_images=four_images)
        for prefix in (b"", b" ", b"\t"):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                window.shortcut(DESKTOP + prefix + b"envVars=VKD3D_SWAPCHAIN_IMAGES=3\n", four_images=True)

    def test_four_images_cli_is_launch_only(self):
        for action in ("install", "restore", "probe"):
            with self.subTest(action=action):
                result = subprocess.run([sys.executable, "-B", window.__file__, action, "--four-images"],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--four-images only applies to launch", result.stderr)

    def test_memory_trace_changes_only_the_private_budget_flag(self):
        budget = b"VKD3D_CONFIG=no_upload_hvv"
        options = budget + rb" VKD3D_DEBUG=info VKD3D_LOG_FILE=C:\stratos-xr\msfs-vkd3d.log "
        source = DESKTOP.replace(b"envVars=", b"envVars=" + options)
        for wsi in (True, False):
            original = window.shortcut(source, wsi=wsi)
            self.assertEqual(window.shortcut(source, wsi=wsi, memory_trace=True),
                             original.replace(budget, budget + b",log_memory_budget"))
        for invalid in (DESKTOP, source.replace(budget, budget + b",log_memory_budget"),
                        source.replace(budget, b"X" + budget), source.replace(budget, budget + b" " + budget),
                        source.replace(b"DEBUG=info", b"DEBUG=warn"), source.replace(b"msfs-vkd3d", b"other")):
            with self.assertRaises(ValueError):
                window.shortcut(invalid, memory_trace=True)

    def test_boot_rate_is_launch_only_and_rejects_existing_limits(self):
        base = window.shortcut(DESKTOP, wsi=True, pace=True)
        trial = window.shortcut(DESKTOP, wsi=True, pace=True, boot_30hz=True)
        self.assertEqual(trial.replace(b" VKD3D_FRAME_RATE=30", b""), base)
        self.assertNotIn(b"FRAME_RATE", base)
        for name in (b"VKD3D_FRAME_RATE", b"vkd3d_frame_rate"):
            with self.assertRaisesRegex(ValueError, "FRAME_RATE"):
                window.shortcut(DESKTOP.replace(b"envVars=", b"envVars=" + name + b"=45 "))
        for kw in ({}, dict(wsi=True, pace=True), dict(wsi=True, pace=True, gpu_color=True,
                                                        conversion_meta=True, four_images=True)):
            with self.assertRaisesRegex(ValueError, "Boot rate"):
                window.launch(boot_30hz=True, **kw)

    def test_blit_timing_only_uses_private_wsi_log(self):
        options = rb"VKD3D_CONFIG=no_upload_hvv VKD3D_DEBUG=info VKD3D_LOG_FILE=C:\stratos-xr\msfs-vkd3d.log "
        source = DESKTOP.replace(b"envVars=", b"envVars=" + options)
        marker = b" VKD3D_WINDOW_BLIT_TIMING=1"
        for memory in (False, True):
            base = window.shortcut(source, wsi=True, pace=True, memory_trace=memory)
            trial = window.shortcut(source, wsi=True, pace=True, memory_trace=memory, blit_timing=True)
            self.assertEqual(trial.count(marker), 1)
            self.assertEqual(trial.replace(marker, b""), base)
        with self.assertRaises(ValueError):
            window.shortcut(source, blit_timing=True)
        for invalid in (DESKTOP, source.replace(b"DEBUG=info", b"DEBUG=warn"),
                        source.replace(b"msfs-vkd3d", b"unrelated"),
                        source.replace(b"envVars=", b"envVars=vkd3d_window_blit_timing=0 ")):
            with self.assertRaises(ValueError):
                window.shortcut(invalid, wsi=True, blit_timing=True)
        for action in ("install", "launch", "restore", "probe"):
            args = [sys.executable, "-B", window.__file__, action, "--blit-timing"]
            result = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("--blit-timing requires launch --wsi", result.stderr)

    def test_sync_changes_only_single_instance_driver_field(self):
        config = (b"version=adrenotools-Turnip_Gen8_V37;blacklistedExtensions=;maxDeviceMemory=0;"
                  b"adrenotoolsTurnip=1;frameSync=Never")
        for eol in (b"\n", b"\r\n"):
            desktop = NATIVE_DESKTOP.replace(b"screenSize", b"[Extra Data]\nscreenSize").replace(b"\n", eol)
            result = window.normal_sync(desktop, config)
            override = b"graphicsDriverConfig=" + config.replace(b"Never", b"Normal") + eol
            self.assertEqual(result, desktop.replace(b"screenSize", override + b"screenSize"))
            for conflicting in (result, NATIVE_DESKTOP, desktop + b"frameSync=Always\n",
                                desktop.replace(b"envVars=", b"envVars=WRAPPER_DISABLE_PRESENT_WAIT=1 ")):
                with self.assertRaises(ValueError):
                    window.normal_sync(conflicting, config)
        for bad in (config + b";frameSync=Never", config.replace(b"Never", b"Always"),
                    config.replace(b"Turnip=1", b"Turnip=0"), config + b"\nenvVars=wrong"):
            with self.assertRaises(ValueError):
                window.normal_sync(desktop, bad)


class Window1080InstallTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.window_config = self.root / window.CFG
        self.window_config.parent.mkdir(parents=True)
        self.window_config.write_bytes(ORIGINAL)
        self.entry = self.root / window.ENTRY
        self.entry.parent.mkdir(parents=True)
        self.view_desktop = self.root / window.DESKTOP / "StratosView.desktop"
        self.view_desktop.write_bytes(DESKTOP)
        self.save = self.root / window.SAVE
        (self.root / fex.BASE).mkdir(parents=True)

        directories = {name: fields[0] for name, fields in window.LIBS.items()}
        self.stocks = {name: b"MZstock " + name.encode() for name in directories}
        self.builds = {
            "mfmediaengine.dll": b"MZ".ljust(64) + b"Wine builtin DLL\0stratosmedia\0Queued session shutdown.\n\0",
            "d3d12core.dll": b"MZ\0VKD3D_WINDOW_PRESENT\0window-present-\0",
        }
        self.alternates = self.builds | {
            "mfmediaengine.dll": b"MZ".ljust(64) + b"Stratos local PE\0stratosmedia\0Queued session shutdown.\n\0",
        }
        self.targets = {name: self.root / window.DRIVE / "windows/system32" / name for name in directories}
        self.artifacts = {name: self.root / "build" / directory / name for name, directory in directories.items()}
        for name in directories:
            self.targets[name].parent.mkdir(parents=True, exist_ok=True)
            self.targets[name].write_bytes(self.stocks[name])
            self.artifacts[name].parent.mkdir(parents=True, exist_ok=True)
            self.artifacts[name].write_bytes(self.builds[name])
        libraries = {name: (directory, fex.sha(self.stocks[name])) for name, directory in directories.items()}
        fixture = patch.multiple(window, ROOT=self.root, LIBS=libraries, private=self.private)
        fixture.start()
        self.addCleanup(fixture.stop)
        stage = patch.object(fex, "private", self.private)
        stage.start()
        self.addCleanup(stage.stop)
        check = patch.object(window, "check_build")
        self.check_build = check.start()
        self.addCleanup(check.stop)

    def private(self, command, data=None):
        return subprocess.run(["sh", "-ec", command], cwd=self.root, input=data, capture_output=True,
                              check=True).stdout

    def assert_dlls(self, expected):
        self.assertEqual({name: path.read_bytes() for name, path in self.targets.items()}, expected)

    def graphics_fixture(self, folder, markers):
        name = "d3d12core.dll"
        path = self.root / "build" / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = self.alternates[name] + b"".join(marker + b"\0" for marker in markers)
        path.write_bytes(data)
        return path, data

    def test_tail_pacing_preserves_preload_and_checks_specific_build(self):
        flags = dict(wsi=True, pace=True, alloc_stats=True)
        markers = (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE", window.ALLOC_STATS_MARKER)
        _, extended = self.graphics_fixture("window-pace-2816", markers + (b"extended",))
        path, tail = self.graphics_fixture("window-pace-tail", markers + (b"tail",))
        (self.root / window.HOME / ".container").write_bytes(b'{"id":4,"envVars":"UNCHANGED=1"}')
        with patch.multiple(window, PACE_TAIL_SHA256=fex.sha(tail), PACE_2816_SHA256=fex.sha(extended)), \
                patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut") as start:
            for op in (window.install, window.launch):
                with self.assertRaisesRegex(ValueError, "--tail-pace"):
                    op(wsi=True, pace=True, pace_tail=True)
                with self.assertRaisesRegex(ValueError, "--extend-pace"):
                    op(**flags, pace_2816=True, pace_tail=True)
            window.install(**flags, pace_2816=True)
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch(**flags, pace_tail=True)
            window.install(**flags, pace_tail=True)
            self.assert_dlls(self.alternates | {"d3d12core.dll": tail})
            window.launch(**flags, pace_tail=True)
            self.assertEqual(prepare.call_args.args[0], window.shortcut(DESKTOP, **flags))
            start.assert_called_once()
            path.write_bytes(extended)
            with self.assertRaisesRegex(ValueError, "Unrecognized"):
                window.install(**flags, pace_tail=True)
            path.unlink()
            window.install(**flags, pace_2816=True)
            self.assert_dlls(self.alternates | {"d3d12core.dll": extended})
            window.restore()
            self.assert_dlls(self.stocks)

    def test_extended_pacing_preserves_shortcut_and_independent_rollback(self):
        flags = dict(wsi=True, pace=True, alloc_stats=True)
        markers = (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE", window.ALLOC_STATS_MARKER)
        _, baseline = self.graphics_fixture("window-alloc-stats", markers)
        path, extended = self.graphics_fixture("window-pace-2816", markers + (b"extended",))
        (self.root / window.HOME / ".container").write_bytes(b'{"id":4,"envVars":"UNCHANGED=1"}')
        with patch.multiple(window, ALLOC_STATS_SHA256=fex.sha(baseline),
                            PACE_2816_SHA256=fex.sha(extended)), \
                patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut") as start:
            for op in (window.install, window.launch):
                with self.assertRaisesRegex(ValueError, "--extend-pace"):
                    op(wsi=True, pace=True, pace_2816=True)
            window.install(**flags)
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch(**flags, pace_2816=True)
            window.install(**flags, pace_2816=True)
            self.assert_dlls(self.alternates | {"d3d12core.dll": extended})
            window.launch(**flags, pace_2816=True)
            self.assertEqual(prepare.call_args.args[0], window.shortcut(DESKTOP, **flags))
            start.assert_called_once()
            path.write_bytes(baseline)
            with self.assertRaisesRegex(ValueError, "Unrecognized"):
                window.install(**flags, pace_2816=True)
            path.unlink()
            window.install(**flags)
            self.assert_dlls(self.alternates | {"d3d12core.dll": baseline})
            window.restore()
            self.assert_dlls(self.stocks)
            self.assertEqual(self.window_config.read_bytes(), ORIGINAL)

    def test_scratch_stats_install_launch_switch_and_restore(self):
        name = "d3d12core.dll"
        flags = dict(wsi=True, pace=True, alloc_stats=True)
        markers = (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE", window.ALLOC_STATS_MARKER)
        _, alloc = self.graphics_fixture("window-alloc-stats", markers)
        path, scratch = self.graphics_fixture("window-scratch-stats", markers + (window.SCRATCH_STATS_MARKER,))
        container = self.root / window.HOME / ".container"
        container.write_bytes(b'{"id":4,"envVars":""}')
        with patch.multiple(window, ALLOC_STATS_SHA256=fex.sha(alloc), SCRATCH_STATS_SHA256=fex.sha(scratch)), \
                patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut") as start:
            window.install(**flags)
            self.assert_dlls(self.alternates | {name: alloc})
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch(**flags, scratch_stats=True)
            window.install(**flags, scratch_stats=True)
            self.assert_dlls(self.alternates | {name: scratch})
            window.launch(**flags, scratch_stats=True)
            self.assertEqual(prepare.call_args.args[0], window.shortcut(DESKTOP, **flags))
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            self.assertEqual(self.view_desktop.read_bytes(), DESKTOP)
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch(**flags)
            path.write_bytes(alloc)
            with self.assertRaisesRegex(ValueError, "Unrecognized diagnostic"):
                window.install(**flags, scratch_stats=True)
            with patch.object(window, "SCRATCH_STATS_SHA256", fex.sha(alloc)):
                with self.assertRaisesRegex(ValueError, "Unrecognized diagnostic"):
                    window.install(**flags, scratch_stats=True)
            path.unlink()
            window.install(**flags)
            self.assert_dlls(self.alternates | {name: alloc})
            self.targets[name].write_bytes(scratch)
            window.restore()
            self.assert_dlls(self.stocks)
            self.assertEqual(self.window_config.read_bytes(), ORIGINAL)
            self.assertEqual(container.read_bytes(), b'{"id":4,"envVars":""}')
            start.assert_called_once()

    def test_cmdpool_trim_switches_and_rolls_back_with_same_dll_for_both_modes(self):
        name = "d3d12core.dll"
        flags = dict(wsi=True, pace=True, alloc_stats=True, scratch_stats=True, fex_lifetime=True)
        markers = (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE", window.ALLOC_STATS_MARKER, window.SCRATCH_STATS_MARKER)
        _, scratch = self.graphics_fixture("window-scratch-stats", markers)
        candidate_path, candidate = self.graphics_fixture("window-cmdpool-trim", markers + (window.CMDPOOL_TRIM_ENV,))
        container = self.root / window.HOME / ".container"
        clean = b'{"id":4,"envVars":""}'
        container.write_bytes(clean)
        with patch.multiple(window, SCRATCH_STATS_SHA256=fex.sha(scratch), CMDPOOL_TRIM_SHA256=fex.sha(candidate)), \
                patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut") as start:
            window.install(**flags)
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch(**flags, cmdpool_trim="control")
            window.install(**flags, cmdpool_trim="control")
            self.assert_dlls(self.alternates | {name: candidate})
            window.launch(**flags, cmdpool_trim="control", gpu_color=True)
            control_arguments, control_settings = prepare.call_args
            window.launch(**flags, cmdpool_trim="trim", gpu_color=True)
            trim_arguments, trim_settings = prepare.call_args
            self.assertEqual(trim_arguments[0], control_arguments[0].replace(
                window.CMDPOOL_TRIM_ENV + b"=0", window.CMDPOOL_TRIM_ENV + b"=1"))
            self.assertEqual(trim_settings, control_settings)
            self.assertEqual(control_arguments[0].count(window.CMDPOOL_TRIM_ENV + b"=0"), 1)
            self.check_build.assert_called_with("lifetime")
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            self.assertEqual(self.view_desktop.read_bytes(), DESKTOP)
            self.assertEqual(container.read_bytes(), clean)
            self.assertEqual((self.save / (name + ".original")).read_bytes(), self.stocks[name])
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch(**flags)

            for env in (window.CMDPOOL_TRIM_ENV + b"=0", window.CMDPOOL_TRIM_ENV.lower() + b"=1"):
                container.write_bytes(b'{"id":4,"envVars":"' + env + b'"}')
                with self.assertRaisesRegex(ValueError, "Existing container diagnostic override"):
                    window.launch(**flags, cmdpool_trim="trim")
                with self.assertRaisesRegex(ValueError, "Unexpected benchmark environment"):
                    window.shortcut(DESKTOP.replace(b"envVars=", b"envVars=" + env + b" "),
                                    wsi=True, pace=True, alloc_stats=True, scratch_stats=True, cmdpool_trim="control")
            container.write_bytes(clean)
            candidate_path.write_bytes(scratch)
            with self.assertRaisesRegex(ValueError, "Unrecognized diagnostic"):
                window.install(**flags, cmdpool_trim="trim")
            with patch.object(window, "CMDPOOL_TRIM_SHA256", fex.sha(scratch)):
                with self.assertRaisesRegex(ValueError, "Unrecognized diagnostic"):
                    window.install(**flags, cmdpool_trim="trim")
            candidate_path.unlink()
            window.install(**flags)
            self.assert_dlls(self.alternates | {name: scratch})
            self.targets[name].write_bytes(candidate)
            window.restore()
            self.assert_dlls(self.stocks)
            self.assertEqual(self.window_config.read_bytes(), ORIGINAL)
            self.assertEqual(start.call_count, 2)

    def test_texture_shadow_has_pinned_dll_temporary_environment_and_scratch_rollback(self):
        name = "d3d12core.dll"
        flags = dict(wsi=True, pace=True, alloc_stats=True, scratch_stats=True, fex_lifetime=True)
        markers = (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE", window.ALLOC_STATS_MARKER, window.SCRATCH_STATS_MARKER)
        _, scratch = self.graphics_fixture("window-scratch-stats", markers)
        path, candidate = self.graphics_fixture("window-texture-shadow", markers + (window.TEXTURE_SHADOW_ENV,))
        container = self.root / window.HOME / ".container"
        clean = b'{"id":4,"envVars":""}'
        container.write_bytes(clean)
        with patch.multiple(window, SCRATCH_STATS_SHA256=fex.sha(scratch), TEXTURE_SHADOW_SHA256=fex.sha(candidate)), \
                patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut") as start:
            window.install(**flags)
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch(**flags, texture_shadow=True)
            window.install(**flags, texture_shadow=True)
            self.assert_dlls(self.alternates | {name: candidate})
            window.launch(**flags, texture_shadow=True, gpu_color=True, conversion_meta=True)
            self.check_build.assert_called_with("lifetime")
            ordinary = window.shortcut(DESKTOP, wsi=True, pace=True, alloc_stats=True)
            self.assertEqual(prepare.call_args.args[0], ordinary.replace(
                window.ALLOC_STATS_MARKER + b"=1", window.ALLOC_STATS_MARKER + b"=1 " + window.TEXTURE_SHADOW_ENV + b"=1"))
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            self.assertEqual(self.view_desktop.read_bytes(), DESKTOP)
            self.assertEqual(container.read_bytes(), clean)
            for env in (window.TEXTURE_SHADOW_ENV + b"=0", window.TEXTURE_SHADOW_ENV.lower() + b"=1"):
                container.write_bytes(b'{"id":4,"envVars":"' + env + b'"}')
                with self.assertRaisesRegex(ValueError, "Existing container diagnostic override"):
                    window.launch(**flags, texture_shadow=True)
                with self.assertRaisesRegex(ValueError, "Unexpected benchmark environment"):
                    window.shortcut(DESKTOP.replace(b"envVars=", b"envVars=" + env + b" "),
                                    wsi=True, pace=True, alloc_stats=True, scratch_stats=True, texture_shadow=True)
            container.write_bytes(clean)
            path.write_bytes(scratch)
            with self.assertRaisesRegex(ValueError, "Unrecognized diagnostic"):
                window.install(**flags, texture_shadow=True)
            with patch.object(window, "TEXTURE_SHADOW_SHA256", fex.sha(scratch)):
                with self.assertRaisesRegex(ValueError, "Unrecognized diagnostic"):
                    window.install(**flags, texture_shadow=True)
            path.unlink()
            window.install(**flags)
            self.assert_dlls(self.alternates | {name: scratch})
            self.targets[name].write_bytes(candidate)
            window.restore()
            self.assert_dlls(self.stocks)
            self.assertEqual(self.window_config.read_bytes(), ORIGINAL)
            start.assert_called_once()

    def test_gpu_queue_programmatic_conflicts_fail_before_accessing_container(self):
        with patch.object(window, "private") as private:
            for operation in (window.install, window.launch):
                for options in ({}, {"wsi": True}, {"pace": True}, {"wsi": True, "pace": True, "control": True},
                                {"wsi": True, "pace": True, "alloc_stats": True}):
                    with self.subTest(action=operation.__name__, options=options), self.assertRaisesRegex(ValueError, "--gpu-queue"):
                        operation(gpu_queue=True, **options)
            for conflict in ("blit_timing", "four_images", "profiled"):
                with self.subTest(conflict=conflict), self.assertRaisesRegex(ValueError, "--gpu-queue"):
                    window.launch(gpu_queue=True, wsi=True, pace=True, **{conflict: True})
            private.assert_not_called()

    def test_switch_allocation_stats_gpu_queue_default_and_restore(self):
        name = "d3d12core.dll"
        markers = (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE")
        _, alloc = self.graphics_fixture("window-alloc-stats", markers + (window.ALLOC_STATS_MARKER,))
        path, gpu = self.graphics_fixture("window-gpu-queue", markers + (window.GPU_QUEUE_MARKER,))
        _, paced_wsi = self.graphics_fixture("window-paced-wsi", markers)
        container = self.root / window.HOME / ".container"
        config = b'{"id":4,"envVars":"UNCHANGED=1"}'
        container.write_bytes(config)
        options = {"wsi": True, "pace": True}
        backup = self.save / (name + ".original")
        with patch.multiple(window, ALLOC_STATS_SHA256=fex.sha(alloc), GPU_QUEUE_SHA256=fex.sha(gpu),
                            PACE_WSI_SHA256=fex.sha(paced_wsi)), \
                patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut") as start:
            window.install(**options, alloc_stats=True)
            self.assert_dlls(self.alternates | {name: alloc})
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch(**options, gpu_queue=True)
            window.install(**options, gpu_queue=True)
            self.assert_dlls(self.alternates | {name: gpu})
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            self.assertEqual(self.view_desktop.read_bytes(), DESKTOP)
            self.assertEqual(self.window_config.read_bytes(), NATIVE)
            self.assertEqual(backup.read_bytes(), self.stocks[name])
            for flags in ({}, {"alloc_stats": True, "steam_tray": True, "tray_clock": True}):
                with self.subTest(flags=flags), self.assertRaises(subprocess.CalledProcessError):
                    window.launch(**options, **flags)
            prepare.assert_not_called()
            start.assert_not_called()
            window.launch(**options, gpu_queue=True, gpu_color=True, conversion_meta=True)
            prepare.assert_called_once_with(window.shortcut(DESKTOP, **options, gpu_queue=True),
                                            conversion_trace=False, conversion_meta=True, gpu_color=True)
            start.assert_called_once()
            self.assertEqual(container.read_bytes(), config)
            window.install(**options, alloc_stats=True)
            self.assert_dlls(self.alternates | {name: alloc})
            window.install(**options, gpu_queue=True)
            path.unlink()
            window.install(**options)
            self.assert_dlls(self.alternates | {name: paced_wsi})
            self.targets[name].write_bytes(gpu)
            window.install()
            self.assert_dlls(self.alternates)
            self.targets[name].write_bytes(gpu)
            window.restore()
            self.assert_dlls(self.stocks)
            self.assertEqual(self.window_config.read_bytes(), ORIGINAL)

    def test_gpu_queue_rejects_wrong_hash_and_mislabeled_variants(self):
        markers = (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE")
        path, candidate = self.graphics_fixture("window-gpu-queue", markers + (window.GPU_QUEUE_MARKER,))
        flags = {"diagnostic": True, "pace": True, "gpu_queue": True}
        path.write_bytes(candidate + b"altered")
        with patch.object(window, "GPU_QUEUE_SHA256", fex.sha(candidate)), self.assertRaisesRegex(ValueError, "Unrecognized"):
            window.alternate(path.name, **flags)
        for wrong in (candidate.replace(window.GPU_QUEUE_MARKER + b"\0", window.GPU_QUEUE_MARKER + b"_OTHER\0"),
                      candidate.replace(b"VKD3D_WINDOW_WSI\0", b"VKD3D_WINDOW_WSI_OTHER\0"),
                      candidate + window.ALLOC_STATS_MARKER + b"\0"):
            path.write_bytes(wrong)
            with patch.object(window, "GPU_QUEUE_SHA256", fex.sha(wrong)), self.assertRaisesRegex(ValueError, "Unrecognized"):
                window.alternate(path.name, **flags)
        self.artifacts[path.name].write_bytes(candidate)
        with self.assertRaisesRegex(ValueError, "Missing alternate"):
            window.alternate(path.name)
        self.artifacts[path.name].write_bytes(self.builds[path.name])
        self.graphics_fixture("window-paced-wsi", markers + (window.GPU_QUEUE_MARKER,))
        with patch.object(window, "PACE_WSI_SHA256", fex.sha(candidate)), self.assertRaisesRegex(ValueError, "Unrecognized"):
            window.alternate(path.name, diagnostic=True, pace=True)

    def test_gpu_queue_rejects_environment_overrides_on_install_and_launch(self):
        markers = (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE", window.GPU_QUEUE_MARKER)
        _, candidate = self.graphics_fixture("window-gpu-queue", markers)
        flags = {"wsi": True, "pace": True, "gpu_queue": True}
        container = self.root / window.HOME / ".container"
        with patch.object(window, "GPU_QUEUE_SHA256", fex.sha(candidate)), \
                patch("scripts.window_hwvideo.prepare") as prepare, patch.object(window, "start_shortcut") as start:
            container.write_bytes(b'{"id":4,"envVars":""}')
            window.install(**flags)
            for key in (b"VKD3D_WINDOW_GPU_QUEUE=0", b"vkd3d_window_gpu_queue=1",
                        b"VKD3D_WINDOW_BLIT_TIMING=1", b"VKD3D_SWAPCHAIN_IMAGES=4",
                        b"tu_autotune_algo=profiled"):
                for place in ("shortcut", "container"):
                    container.write_bytes(b'{"id":4,"envVars":"' + (key if place == "container" else b"") + b'"}')
                    self.view_desktop.write_bytes(DESKTOP.replace(b"envVars=", b"envVars=" + key + b" ")
                                                  if place == "shortcut" else DESKTOP)
                    for operation in (window.install, window.launch):
                        with self.subTest(key=key, place=place, action=operation.__name__), self.assertRaises(ValueError):
                            operation(**flags)
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            prepare.assert_not_called()
            start.assert_not_called()

    def test_allocation_stats_install_and_launch_require_explicit_flags(self):
        for operation in (window.install, window.launch):
            for flags in ({}, {"pace": True}, {"wsi": True}, {"pace": True, "control": True},
                          {"pace": True, "wsi": True, "control": True}):
                with self.subTest(operation=operation.__name__, flags=flags), patch.object(window, "private") as private:
                    with self.assertRaisesRegex(ValueError, "requires --pace --wsi"):
                        operation(alloc_stats=True, **flags)
                    private.assert_not_called()

    def test_allocation_stats_requires_pinned_dll_and_can_switch_or_restore(self):
        wsi, pace = b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE"
        name = "d3d12core.dll"
        path, alloc = self.graphics_fixture("window-alloc-stats", (wsi, pace, window.ALLOC_STATS_MARKER))
        _, paced_wsi = self.graphics_fixture("window-paced-wsi", (wsi, pace))
        _, paced = self.graphics_fixture("window-paced", (pace,))
        _, wsi_only = self.graphics_fixture("window-wsi-diagnostic", (wsi,))
        container = self.root / window.HOME / ".container"
        original_container = b'{"id":4,"envVars":"UNCHANGED=1"}'
        container.write_bytes(original_container)
        options = {"alloc_stats": True, "wsi": True, "pace": True}

        with patch.multiple(window, ALLOC_STATS_SHA256=fex.sha(alloc), PACE_WSI_SHA256=fex.sha(paced_wsi),
                            PACE_SHA256=fex.sha(paced), WSI_SHA256=fex.sha(wsi_only)):
            window.install(**options)
            self.assert_dlls(self.alternates | {name: alloc})
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            self.assertEqual(self.view_desktop.read_bytes(), DESKTOP)
            self.assertEqual(self.window_config.read_bytes(), NATIVE)
            with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                    patch.object(window, "start_shortcut") as start:
                window.launch(**options)
                prepare.assert_called_once_with(window.shortcut(DESKTOP, **options),
                                                conversion_trace=False, conversion_meta=False)
                start.assert_called_once()
                with self.assertRaises(subprocess.CalledProcessError):
                    window.launch(wsi=True, pace=True)
                start.assert_called_once()
                for opts in (options, {"steam_tray": True}):
                    with self.assertRaises(ValueError):
                        window.launch(**opts, tray_clock=True)
                clock = self.root / "build/window-tray/ClockStratosTray.exe"
                clock.parent.mkdir()
                clock.write_bytes(b"MZclock")
                with patch.object(window, "CLOCK_TRAY_SHA256", fex.sha(b"MZclock")):
                    window.launch(**options, tray_clock=True, steam_tray=True)
                    self.assertEqual(prepare.call_args.args[0], window.shortcut(DESKTOP, **options).replace(
                        b"StratosUITest.exe", b"ClockStratosTray.exe"))
                    clock.write_bytes(b"MZother")
                    with self.assertRaises(ValueError):
                        window.launch(**options, tray_clock=True, steam_tray=True)
                    self.assertEqual(start.call_count, 2)
            self.assertEqual(container.read_bytes(), original_container)
            for flags, data in (({"pace": True, "wsi": True}, paced_wsi),
                                ({"pace": True, "control": True}, paced_wsi), ({"pace": True}, paced),
                                ({"wsi": True}, wsi_only), ({}, self.alternates[name])):
                with self.subTest(flags=flags):
                    window.install(**flags)
                    self.assert_dlls(self.alternates | {name: data})
                    window.install(**options)
                    self.assert_dlls(self.alternates | {name: alloc})
            path.unlink()
            window.install(wsi=True, pace=True)
            self.assert_dlls(self.alternates | {name: paced_wsi})
            self.targets[name].write_bytes(alloc)
            window.restore()
            self.assert_dlls(self.stocks)
            self.assertEqual(self.window_config.read_bytes(), ORIGINAL)
            self.assertEqual(self.artifacts[name].read_bytes(), self.builds[name])

    def test_allocation_stats_rejects_mismatched_hash_or_markers(self):
        wsi, pace = b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE"
        path, candidate = self.graphics_fixture("window-alloc-stats", (wsi, pace, window.ALLOC_STATS_MARKER))
        flags = {"diagnostic": True, "pace": True, "alloc_stats": True}
        name = path.name
        with patch.object(window, "ALLOC_STATS_SHA256", fex.sha(candidate)):
            path.write_bytes(candidate + b"changed")
            with self.assertRaisesRegex(ValueError, "Unrecognized diagnostic"):
                window.alternate(name, **flags)
        for marker, replacement in ((b"MZ", b"ZZ"), (wsi, b"INVALID"), (pace, b"INVALID"),
                                    (window.ALLOC_STATS_MARKER + b"\0", window.ALLOC_STATS_MARKER + b"_INVALID\0")):
            wrong = candidate.replace(marker, replacement, 1)
            path.write_bytes(wrong)
            with self.subTest(marker=marker), patch.object(window, "ALLOC_STATS_SHA256", fex.sha(wrong)):
                with self.assertRaisesRegex(ValueError, "Unrecognized diagnostic"):
                    window.alternate(name, **flags)
        self.artifacts[name].write_bytes(candidate)
        with self.assertRaisesRegex(ValueError, "Missing alternate"):
            window.install()
        self.artifacts[name].write_bytes(self.builds[name])
        self.graphics_fixture("window-paced-wsi", (wsi, pace, window.ALLOC_STATS_MARKER))
        with patch.object(window, "PACE_WSI_SHA256", fex.sha(candidate)):
            with self.assertRaisesRegex(ValueError, "Unrecognized diagnostic"):
                window.install(pace=True, wsi=True)
        self.assert_dlls(self.stocks)
        self.assertFalse(self.entry.exists())

    def test_allocation_stats_rejects_inherited_overrides(self):
        _, candidate = self.graphics_fixture("window-alloc-stats",
                                            (b"VKD3D_WINDOW_WSI", b"VKD3D_WINDOW_PACE", window.ALLOC_STATS_MARKER))
        options = {"wsi": True, "pace": True, "alloc_stats": True}
        container = self.root / window.HOME / ".container"
        container.write_bytes(b'{"id":4,"envVars":""}')
        with patch.object(window, "ALLOC_STATS_SHA256", fex.sha(candidate)):
            window.install(**options)
            with patch("scripts.window_hwvideo.prepare") as prepare, patch.object(window, "start_shortcut") as start:
                for env in (b"VKD3D_WINDOW_ALLOC_STATS=0", b"vkd3d_window_alloc_stats=1",
                            b"VKD3D_WINDOW_ALLOC_STATS=1 vkd3d_window_alloc_stats=1"):
                    config = b'{"id":4,"envVars":"' + env + b'"}'
                    container.write_bytes(config)
                    for operation in (window.install, window.launch):
                        with self.subTest(env=env, operation=operation.__name__), self.assertRaises(ValueError):
                            operation(**options)
                    self.assertEqual(container.read_bytes(), config)
                self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
                prepare.assert_not_called()
                start.assert_not_called()

    def test_l1_layout_only_changes_required_library(self):
        window.install(l1_layout=True)
        self.check_build.assert_called_with("l1-layout")
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            window.launch(l1_layout=True)
            self.check_build.assert_called_with("l1-layout")
            self.assertEqual(prepare.call_args.args[0], NATIVE_DESKTOP)
        for other in ("link_stats", "cache_stats", "helper_mib", "fex_lifetime"):
            with self.assertRaises(ValueError):
                window.install(l1_layout=True, **{other: 32 if other == "helper_mib" else True})

    def test_fex_collect_uses_same_build_and_only_changes_temporary_shortcut(self):
        container = self.root / window.HOME / ".container"
        clean = b'{"id":4,"envVars":""}'
        container.write_bytes(clean)
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            for mode, value in (("control", b"0"), ("exit", b"1")):
                window.install(fex_collect=mode)
                self.check_build.assert_called_with("collect")
                self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
                window.launch(fex_collect=mode)
                self.check_build.assert_called_with("collect")
                self.assertEqual(prepare.call_args.args[0], NATIVE_DESKTOP.replace(
                    b"PRESENT=1\n", b"PRESENT=1 " + window.FEX_COLLECT_ENV + b"=" + value + b"\n"))
                self.assertEqual(container.read_bytes(), clean)
            window.install(fex_lifetime=True)
            window.launch(fex_lifetime=True)
            self.check_build.assert_called_with("lifetime")
            self.assertEqual(prepare.call_args.args[0], NATIVE_DESKTOP)
            for value in (b"0", b"1", b""):
                env = window.FEX_COLLECT_ENV.lower() + b"=" + value
                config = b'{"id":4,"envVars":"' + env + b'"}'
                container.write_bytes(config)
                for action in (window.install, window.launch):
                    with self.assertRaisesRegex(ValueError, "Existing container FEX collection override"):
                        action(fex_collect="control")
                self.assertEqual(container.read_bytes(), config)
                with self.assertRaisesRegex(ValueError, "Existing FEX collection override"):
                    window.shortcut(DESKTOP.replace(b"envVars=", b"envVars=" + env + b" "), fex_collect="exit")
        for other in (dict(fex_lifetime=True), dict(helper_mib=32), dict(cache_stats=True),
                      dict(link_stats=True), dict(l1_layout=True)):
            with self.assertRaises(ValueError):
                window.install(fex_collect="exit", **other)

    def test_link_stats_scoped_to_trial_and_existing_v1_archived(self):
        window.install(link_stats=True)
        self.check_build.assert_called_with("link-stats")
        stats = self.root / window.BASE / "window-cache-stats-v1.bin"
        page = struct.pack("<8sIIQ", b"FXCACHE1", 1, 44, 19).ljust(4096, b"\0")
        page = bytearray(page)
        struct.pack_into("<8sII", page, 2048, b"FXLINKS1", 1, 10)
        stats.write_bytes(page)
        container = self.root / window.HOME / ".container"
        container.write_bytes(b'{"id":4,"envVars":""}')
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            window.launch(link_stats=True)
            self.check_build.assert_called_with("link-stats")
            self.assertEqual(prepare.call_args.args[0], NATIVE_DESKTOP.replace(
                b"PRESENT=1\n", b"PRESENT=1 STRATOS_FEX_CACHE_STATS=1 STRATOS_FEX_LINK_STATS=1\n"))
            archived, = self.save.glob("cache-stats.*/window-cache-stats-v1.bin")
            self.assertEqual(archived.read_bytes(), page)
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            container.write_bytes(b'{"id":4,"envVars":"stratos_fex_link_stats=1"}')
            with self.assertRaises(ValueError):
                window.launch(link_stats=True)
        for options in (dict(fex_lifetime=True), dict(helper_mib=32), dict(cache_stats=True)):
            with self.assertRaises(ValueError):
                window.install(link_stats=True, **options)

    def test_cache_stats_scoped_to_trial_and_existing_v1_archived(self):
        window.install(cache_stats=True)
        self.check_build.assert_called_with("cache-stats")
        stats = self.root / window.BASE / "window-cache-stats-v1.bin"
        page = struct.pack("<8sIIQ", b"FXCACHE1", 1, 44, 19).ljust(4096, b"\0")
        container = self.root / window.HOME / ".container"
        container.write_bytes(b'{"id":4,"envVars":""}')
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            window.launch(cache_stats=True)
            self.check_build.assert_called_with("cache-stats")
            self.assertEqual(prepare.call_args.args[0], NATIVE_DESKTOP.replace(
                b"PRESENT=1\n", b"PRESENT=1 STRATOS_FEX_CACHE_STATS=1\n"))
            self.assertFalse(stats.exists())
            stats.write_bytes(page)
            window.launch(cache_stats=True)
            self.assertFalse(stats.exists())
            archived, = self.save.glob("cache-stats.*/window-cache-stats-v1.bin")
            self.assertEqual(archived.read_bytes(), page)
            stats.write_bytes(page)
            window.launch(fex_lifetime=True)
            self.assertEqual(stats.read_bytes(), page)
            self.assertEqual(prepare.call_args.args[0], NATIVE_DESKTOP)
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            for bad in (bytes(4096), page[:-1], page[:-1] + b"x"):
                stats.write_bytes(bad)
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    window.launch(cache_stats=True)
                self.assertEqual(stats.read_bytes(), bad)
            stats.unlink()
            stats.symlink_to(archived)
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch(cache_stats=True)
            self.assertEqual(archived.read_bytes(), page)
            self.assertEqual(prepare.call_count, 3)
        for options in (dict(fex_lifetime=True), dict(helper_mib=32)):
            with self.assertRaises(ValueError):
                window.install(cache_stats=True, **options)
        with self.assertRaises(ValueError):
            window.shortcut(DESKTOP.replace(b"envVars=", b"envVars=stratos_fex_cache_stats=0 "))

    def test_helper_candidate_requires_own_build_and_isolated_profile(self):
        for target in (32, 64):
            window.install(helper_mib=target)
            self.check_build.assert_called_with("helper")
            with patch.object(window, "helper_profile", return_value=b"custom") as custom, \
                    patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                    patch.object(window, "start_shortcut"):
                window.launch(helper_mib=target)
                self.check_build.assert_called_with("helper")
                custom.assert_called_once_with(NATIVE_DESKTOP, target)
                self.assertEqual(prepare.call_args.args[0], b"custom")
                self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
        for action in (window.install, window.launch):
            with self.assertRaises(ValueError):
                action(helper_mib=64, fex_lifetime=True)
            with self.assertRaises(ValueError):
                action(helper_mib=16)

    def test_tray_launch_changes_only_private_executable(self):
        window.install()
        binary = self.root / "build/window-tray/StratosTray.exe"
        binary.parent.mkdir()
        binary.write_bytes(b"MZtray")
        with patch.object(window, "TRAY_SHA256", fex.sha(b"MZtray")), \
                patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            window.launch(steam_tray=True)
            self.assertEqual(prepare.call_args.args[0], NATIVE_DESKTOP.replace(
                b"StratosUITest.exe", b"StratosTray.exe"))
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            paired = NATIVE_DESKTOP + b"StartupWMClass=StratosUITest.exe\n"
            self.assertEqual(window.tray_launcher(paired), paired.replace(
                b"StratosUITest.exe", b"StratosTray.exe"))
            with self.assertRaises(ValueError):
                window.tray_launcher(paired + b"Other=StratosUITest.exe\n")
            window.launch()
            self.assertEqual(prepare.call_args.args[0], NATIVE_DESKTOP)
            with self.assertRaises(ValueError):
                window.tray_launcher(NATIVE_DESKTOP + b"Exec=unexpected\n")
            binary.write_bytes(b"MZchanged")
            with self.assertRaises(ValueError):
                window.launch(steam_tray=True)
            self.assertEqual(prepare.call_count, 2)

    def test_window_private_exec_opt_in(self):
        (self.root / window.HOME / ".container").write_bytes(b'{"id":4,"envVars":""}')
        window.install(private_exec=True)
        self.check_build.assert_called_once_with("private-exec")
        with self.assertRaisesRegex(ValueError, "FEX profile"):
            window.environment_keys([b"stratos_fex_exec_pages=0"])
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"), patch.object(window, "require_new_profile") as check:
            window.launch(private_exec=True)
            check.assert_called_once_with()
            self.check_build.assert_called_with("private-exec")
            for marker in (b"STRATOS_FEX_PROFILE_STATS=1", b"STRATOS_FEX_EXEC_PAGES=1"):
                self.assertEqual(prepare.call_args.args[0].count(marker), 1)
            with self.assertRaisesRegex(ValueError, "Select one FEX build"):
                window.launch(profile_causes=True, private_exec=True)
            self.assertEqual(prepare.call_count, 1)
        self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)

    def test_fex_profile_causes_pinned_variant(self):
        (self.root / window.HOME / ".container").write_bytes(b'{"id":4,"envVars":""}')
        window.install(profile_causes=True)
        self.check_build.assert_called_once_with("profile-causes")
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"), patch.object(window, "require_new_profile") as check:
            window.launch(profile_causes=True)
            check.assert_called_once_with()
            self.check_build.assert_called_with("profile-causes")
            self.assertEqual(prepare.call_args.args[0].count(b"STRATOS_FEX_PROFILE_STATS=1"), 1)
            with self.assertRaisesRegex(ValueError, "Select one FEX build"):
                window.launch(profile_stats=True, profile_causes=True)
            self.assertEqual(prepare.call_count, 1)
        self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)

    def test_fex_profile_stats_temporary_opt_in(self):
        (self.root / window.HOME / ".container").write_bytes(b'{"id":4,"envVars":""}')
        for key in (b"stratos_fex_profile_stats", b"FEX_PROFILESTATS"):
            with self.assertRaisesRegex(ValueError, "FEX profile"):
                window.environment_keys([key + b"=0"])
        window.install(profile_stats=True)
        self.check_build.assert_called_once_with("profile-stats")
        self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"), patch.object(window, "require_new_profile") as check:
            window.launch(profile_stats=True)
            check.assert_called_once_with()
            self.check_build.assert_called_with("profile-stats")
            expected = NATIVE_DESKTOP.replace(b"VKD3D_WINDOW_PRESENT=1",
                                              b"VKD3D_WINDOW_PRESENT=1 STRATOS_FEX_PROFILE_STATS=1")
            prepare.assert_called_once_with(expected, conversion_trace=False, conversion_meta=False)
            with self.assertRaisesRegex(ValueError, "Select one FEX build"):
                window.launch(core_lto=True, profile_stats=True)
            check.side_effect = ValueError("old counters")
            with self.assertRaisesRegex(ValueError, "old counters"):
                window.launch(profile_stats=True)
            self.assertEqual(prepare.call_count, 1)
        self.assertEqual(self.window_config.read_bytes(), NATIVE)

    def test_core_lto_checks_pinned_dll_without_changing_shortcut_or_settings(self):
        window.install(core_lto=True)
        self.check_build.assert_called_once_with("core-lto")
        self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            window.launch(core_lto=True)
            self.check_build.assert_called_with("core-lto")
            prepare.assert_called_once_with(NATIVE_DESKTOP, conversion_trace=False, conversion_meta=False)
            for other in (dict(fex_lifetime=True), dict(helper_mib=32), dict(cache_stats=True),
                          dict(l1_layout=True), dict(link_stats=True), dict(fex_collect="control")):
                with self.assertRaisesRegex(ValueError, "Select one FEX build"):
                    window.launch(core_lto=True, **other)
            self.check_build.side_effect = ValueError("wrong DLL")
            with self.assertRaisesRegex(ValueError, "wrong DLL"):
                window.launch(core_lto=True)
            self.assertEqual(prepare.call_count, 1)
        self.assertEqual(self.window_config.read_bytes(), NATIVE)

    def test_fex_lifetime_requires_explicit_selection_at_install_and_launch(self):
        window.install(fex_lifetime=True)
        self.check_build.assert_called_once_with("lifetime")
        self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            window.launch(fex_lifetime=True)
            self.check_build.assert_called_with("lifetime")
            prepare.assert_called_once_with(NATIVE_DESKTOP, conversion_trace=False, conversion_meta=False)
            self.check_build.side_effect = ValueError("wrong DLL")
            with self.assertRaises(ValueError):
                window.launch()
            self.check_build.assert_called_with("view")
            self.assertEqual(prepare.call_count, 1)
        self.assertEqual(self.window_config.read_bytes(), NATIVE)

    def test_profiled_turnip_never_overrides_a_selected_algorithm_or_mode(self):
        window.install()
        container = self.root / window.HOME / ".container"
        settings = (b'{"id":4,"envVars":"TU_DEBUG=noconform",'
                    b'"graphicsDriverConfig":"version=Turnip;adrenotoolsTurnip=1;frameSync=Never"}')
        container.write_bytes(settings)
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            window.launch(profiled=True)
            self.assertEqual(prepare.call_args.args[0],
                             NATIVE_DESKTOP.replace(b"PRESENT=1\n", b"PRESENT=1 TU_AUTOTUNE_ALGO=profiled\n"))
            self.assertEqual(container.read_bytes(), settings)
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            for override in (b"TU_DEBUG=sysmem", b"TU_DEBUG=noconform,gmem", b"tu_autotune_algo=bandwidth"):
                with self.subTest(override=override):
                    container.write_bytes(settings.replace(b"TU_DEBUG=noconform", override))
                    with self.assertRaises(ValueError):
                        window.launch(profiled=True)
                    with self.assertRaises(ValueError):
                        window.shortcut(DESKTOP.replace(b"envVars=", b"envVars=" + override + b" "), profiled=True)
            container.write_bytes(settings.replace(b"Turnip=1", b"Turnip=0"))
            with self.assertRaises(ValueError):
                window.launch(profiled=True)
            self.assertEqual(prepare.call_count, 1)

    def test_prefer_sysmem_checks_both_environments_and_only_changes_temporary_shortcut(self):
        window.install()
        container = self.root / window.HOME / ".container"
        settings = b'{"id":4,"envVars":"TU_DEBUG=noconform","graphicsDriverConfig":"adrenotoolsTurnip=1"}'
        container.write_bytes(settings)
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut") as start:
            window.launch(prefer_sysmem=True)
            expected = NATIVE_DESKTOP.replace(b"PRESENT=1\n", b"PRESENT=1 TU_AUTOTUNE_ALGO=prefer_sysmem\n")
            self.assertEqual(prepare.call_args.args[0], expected)
            self.assertEqual(container.read_bytes(), settings)
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            self.assertEqual(self.view_desktop.read_bytes(), DESKTOP)
            window.launch()
            self.assertEqual(prepare.call_args.args[0], NATIVE_DESKTOP)
            for env in (b"tu_autotune_algo=bandwidth", b"TU_AUTOTUNE_ALGO=prefer_sysmem", b"TU_DEBUG=noconform,gmem",
                        b"tu_autotune_flags=big_gmem", b"TU_DEBUG_FILE=debug.flags"):
                with self.subTest(env=env):
                    source = DESKTOP.replace(b"envVars=", b"envVars=" + env + b" ")
                    with self.assertRaises(ValueError):
                        window.shortcut(source, prefer_sysmem=True)
                    container.write_bytes(settings.replace(b"TU_DEBUG=noconform", env))
                    with self.assertRaises(ValueError):
                        window.launch(prefer_sysmem=True)
            container.write_bytes(settings.replace(b"adrenotoolsTurnip=1", b"adrenotoolsTurnip=0"))
            with self.assertRaisesRegex(ValueError, "Turnip graphics driver"):
                window.launch(prefer_sysmem=True)
            self.assertEqual(prepare.call_count, 2)
            self.assertEqual(start.call_count, 2)

    def test_heap_sample_requires_meta_gpu_and_only_changes_video_profile(self):
        window.install()
        container = self.root / window.HOME / ".container"
        container.write_bytes(b'{"id":4,"envVars":"WINEESYNC=1"}\n')
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            for kwargs in (dict(), dict(gpu_color=True), dict(conversion_meta=True)):
                with self.assertRaises(ValueError):
                    window.launch(heap_sample=True, **kwargs)
            prepare.assert_not_called()
            window.launch(heap_sample=True, gpu_color=True, conversion_meta=True)
            prepare.assert_called_once_with(NATIVE_DESKTOP, conversion_trace=False, conversion_meta=True,
                                            gpu_color=True, heap_sample=True)
            window.launch()
            prepare.assert_called_with(NATIVE_DESKTOP, conversion_trace=False, conversion_meta=False)
        self.assertEqual(self.window_config.read_bytes(), NATIVE)

    def test_four_images_only_changes_the_private_launch_profile(self):
        window.install()
        container = self.root / window.HOME / ".container"
        settings = b'{"id":4,"envVars":"WINEESYNC=1"}\n'
        container.write_bytes(settings)
        with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                patch.object(window, "start_shortcut"):
            window.launch(four_images=True, gpu_color=True, conversion_meta=True)
            prepare.assert_called_once_with(
                NATIVE_DESKTOP.replace(b"VKD3D_WINDOW_PRESENT=1\n",
                                       b"VKD3D_WINDOW_PRESENT=1 VKD3D_SWAPCHAIN_IMAGES=4\n"),
                conversion_trace=False, conversion_meta=True, gpu_color=True,
            )
            window.launch()
            prepare.assert_called_with(NATIVE_DESKTOP, conversion_trace=False, conversion_meta=False)
        self.assertEqual(self.window_config.read_bytes(), NATIVE)
        self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
        self.assertEqual(self.view_desktop.read_bytes(), DESKTOP)
        self.assertEqual(container.read_bytes(), settings)
        self.assert_dlls(self.alternates)

    def test_four_images_rejects_an_existing_container_override(self):
        window.install()
        container = self.root / window.HOME / ".container"
        for settings in (b'{"id":4,"envVars":"VKD3D_SWAPCHAIN_IMAGES=3"}',
                         b'{"id":4,"envVars":"VKD3D_WINDOW_BLIT_TIMING=1"}',
                         b'{"id":4,"envVars":"vkd3d_swapchain_images=4"}',
                         b'{"id":4,"envVars":"VKD3D_SWAPCHAIN_IMAGES=4 vkd3d_swapchain_images=3"}',
                         b'{"id":4,"envVars":"VKD3D_SWAPCHAIN_IMAGES=4","envVars":""}'):
            with self.subTest(settings=settings), \
                    patch("scripts.window_hwvideo.prepare") as prepare, patch.object(window, "start_shortcut") as start:
                container.write_bytes(settings)
                with self.assertRaises(ValueError):
                    window.launch(four_images=True)
                prepare.assert_not_called()
                start.assert_not_called()
                self.assertEqual(container.read_bytes(), settings)

    def test_wsi_build_switches_and_restores_without_changing_quality(self):
        name = "d3d12core.dll"
        binary = self.root / "build/window-wsi-diagnostic" / name
        binary.parent.mkdir()
        candidate = self.alternates[name] + b"VKD3D_WINDOW_WSI\0"
        binary.write_bytes(candidate)
        with patch.object(window, "WSI_SHA256", fex.sha(candidate)):
            window.install()
            window.install(wsi=True)
            self.assert_dlls(self.alternates | {name: candidate})
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                    patch.object(window, "start_shortcut"):
                window.launch(wsi=True)
                self.assertIn(b" VKD3D_WINDOW_PRESENT=1 VKD3D_WINDOW_WSI=1\n", prepare.call_args.args[0])
                window.launch(control=True)
                prepare.assert_called_with(NATIVE_DESKTOP, conversion_trace=False, conversion_meta=False)
                window.launch(control=True, conversion_meta=True)
                prepare.assert_called_with(NATIVE_DESKTOP, conversion_trace=False, conversion_meta=True)
                with self.assertRaises(subprocess.CalledProcessError):
                    window.launch()
            self.assertEqual(self.window_config.read_bytes(), NATIVE)
            window.install(control=True)
            self.assert_dlls(self.alternates | {name: candidate})
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            binary.write_bytes(candidate + b"modified")
            with self.assertRaises(ValueError):
                window.install(wsi=True)
            window.install()
            self.assert_dlls(self.alternates)
            self.targets[name].write_bytes(candidate)
            binary.unlink()
            window.restore()
            self.assert_dlls(self.stocks)

    def test_pace_with_wsi_and_matching_control(self):
        name = "d3d12core.dll"
        binary = self.root / "build/window-paced-wsi" / name
        binary.parent.mkdir()
        candidate = self.alternates[name] + b"VKD3D_WINDOW_WSI\0VKD3D_WINDOW_PACE\0"
        binary.write_bytes(candidate)
        with patch.object(window, "PACE_WSI_SHA256", fex.sha(candidate)):
            window.install(pace=True, wsi=True)
            self.assert_dlls(self.alternates | {name: candidate})
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                    patch.object(window, "start_shortcut"):
                window.launch(pace=True, wsi=True, gpu_color=True)
                self.assertIn(b" VKD3D_WINDOW_WSI=1 VKD3D_WINDOW_PACE=1\n", prepare.call_args.args[0])
                self.assertTrue(prepare.call_args.kwargs["gpu_color"])
                window.launch(pace=True, control=True)
                self.assertNotIn(b" VKD3D_WINDOW_WSI=", prepare.call_args.args[0])
                self.assertIn(b" VKD3D_WINDOW_PACE=1", prepare.call_args.args[0])
            window.install()
            self.assert_dlls(self.alternates)
            self.assertEqual(self.window_config.read_bytes(), NATIVE)

    def test_pace_opt_in_only_and_reversible(self):
        name = "d3d12core.dll"
        binary = self.root / "build/window-paced" / name
        binary.parent.mkdir()
        candidate = self.alternates[name] + b"VKD3D_WINDOW_PACE\0"
        binary.write_bytes(candidate)
        with patch.object(window, "PACE_SHA256", fex.sha(candidate)):
            window.install(pace=True)
            self.assert_dlls(self.alternates | {name: candidate})
            self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
            with patch("scripts.window_hwvideo.prepare", return_value=("temp", "probe")) as prepare, \
                    patch.object(window, "start_shortcut"):
                window.launch(pace=True, conversion_meta=True)
                self.assertIn(b" VKD3D_WINDOW_PRESENT=1 VKD3D_WINDOW_PACE=1\n", prepare.call_args.args[0])
                with self.assertRaises(subprocess.CalledProcessError):
                    window.launch()
            self.assertEqual(self.window_config.read_bytes(), NATIVE)
            binary.write_bytes(candidate + b"modified")
            with self.assertRaises(ValueError):
                window.install(pace=True)
            binary.unlink()
            window.install()
            self.assert_dlls(self.alternates)
            self.targets[name].write_bytes(candidate)
            window.restore()
            self.assert_dlls(self.stocks)

    def test_back_up_install_retry_and_restore(self):
        window.install()
        self.check_build.assert_called_once_with("view")
        self.assertEqual(self.window_config.read_bytes(), NATIVE)
        self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)
        self.assertEqual(self.view_desktop.read_bytes(), DESKTOP)
        self.assert_dlls(self.alternates)
        self.assertEqual((self.save / "original.opt").read_bytes(), ORIGINAL)
        for name, stock in self.stocks.items():
            self.assertEqual((self.save / f"{name}.original").read_bytes(), stock)
            self.assertEqual(self.artifacts[name].read_bytes(), self.builds[name])

        window.install()
        self.assertEqual((self.save / "original.opt").read_bytes(), ORIGINAL)
        last_config = NATIVE.replace(b"LoDFactor 1.450000", b"LoDFactor 1.300000")
        self.window_config.write_bytes(last_config)
        window.restore()
        self.assert_dlls(self.stocks)
        self.assertEqual(self.window_config.read_bytes(), ORIGINAL)
        self.assertFalse(self.entry.exists())
        self.assertEqual(self.view_desktop.read_bytes(), DESKTOP)
        backup, = self.save.glob("before-restore.*")
        self.assertEqual((backup / "UserCfg.opt").read_bytes(), last_config)
        self.assertEqual((backup / self.entry.name).read_bytes(), NATIVE_DESKTOP)

    def test_migrate_builtin_only_for_install_and_restore(self):
        media = "mfmediaengine.dll"
        window.install()
        self.targets[media].write_bytes(self.builds[media])
        other = self.targets["d3d12core.dll"].stat().st_ino
        with patch.object(window, "start_shortcut") as start:
            with self.assertRaises(subprocess.CalledProcessError):
                window.launch()
            start.assert_not_called()
            window.install()
            self.assert_dlls(self.alternates)
            self.assertEqual(other, self.targets["d3d12core.dll"].stat().st_ino)
            with patch("scripts.window_hwvideo.prepare", side_effect=ValueError("missing hardware")):
                with self.assertRaises(ValueError):
                    window.launch()
                start.assert_not_called()
            entry = "StratosHWtest.desktop"
            with patch("scripts.window_hwvideo.prepare", return_value=(entry, "StratosHWtest")) as prep:
                window.launch()
                prep.assert_called_once_with(NATIVE_DESKTOP, conversion_trace=False, conversion_meta=False)
            start.assert_called_once_with(str(self.root / entry), "StratosHWtest")
        self.targets[media].write_bytes(self.builds[media])
        window.restore()
        self.assert_dlls(self.stocks)

    def test_legacy_build_after_host_rebuild_and_bad_backup(self):
        media = "mfmediaengine.dll"
        window.install()
        self.targets[media].write_bytes(self.builds[media])
        self.artifacts[media].write_bytes(self.builds[media] + b"new timestamp")
        legacy = fex.sha(self.builds[media])
        with self.assertRaises(subprocess.CalledProcessError):
            window.install()
        with patch.object(window, "PREVIOUS_MEDIA", legacy):
            backup = self.save / (media + ".original")
            backup.write_bytes(b"foreign backup")
            with self.assertRaises(subprocess.CalledProcessError):
                window.install()
            with self.assertRaises(subprocess.CalledProcessError):
                window.restore()
            self.assert_dlls(self.builds)
            backup.write_bytes(self.stocks[media])
            window.install()
            self.assertEqual(self.targets[media].read_bytes(), self.alternates[media] + b"new timestamp")
            window.restore()
            self.assert_dlls(self.stocks)

    def test_media_reject_unstamped_or_unix_dependent_artifacts(self):
        media = "mfmediaengine.dll"
        for data in (self.alternates[media], self.builds[media] + b"__wine_unix_call_dispatcher\0",
                     self.builds[media].replace(b"Queued session shutdown", b"no marker")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.artifacts[media].write_bytes(data)
                window.install()
            self.assert_dlls(self.stocks)

    def test_reject_redirected_system32(self):
        window.install()
        system32 = self.root / window.SYSTEM32
        shared = self.root / "shared"
        system32.rename(shared)
        system32.symlink_to(shared, target_is_directory=True)
        with patch.object(window, "start_shortcut") as start:
            for action in (window.install, window.restore, window.launch, window.probe):
                with self.subTest(action=action), self.assertRaises(subprocess.CalledProcessError):
                    action()
            start.assert_not_called()
        self.assert_dlls(self.alternates)

    def test_probe_clears_old_report_and_rejects_missing_or_failed_results(self):
        exe = "StratosMediaProbe.exe"
        (self.root / "build" / exe).write_bytes(b"MZprobe")
        report = self.root / window.BASE / "media-probe.txt"
        report.write_bytes(b"result=pass\n")
        with (patch.object(window, "start_shortcut") as start,
              patch.object(window.time, "sleep"),
              patch.object(window.subprocess, "check_output") as read):
            read.side_effect = [b"", b"result=pass\n"]
            window.probe()
            self.assertEqual(report.read_bytes(), b"")
            entry = self.root / window.DESKTOP / "StratosMediaProbe.desktop"
            start.assert_called_once_with(str(entry), "StratosMediaProbe")
            self.assertIn(b"container_id=4\n", entry.read_bytes())
            self.assertEqual((self.root / window.BASE / exe).read_bytes(), b"MZprobe")
            read.side_effect = None
            read.return_value = b"result=failed\nreason=missing-shutdown-marker\n"
            with self.assertRaisesRegex(ValueError, "missing-shutdown-marker"):
                window.probe()
            read.return_value = b"result=pass-fake\n"
            with self.assertRaisesRegex(ValueError, "failed"):
                window.probe()
            read.return_value = b""
            with self.assertRaisesRegex(ValueError, "timed out"):
                window.probe()

    def test_recover_from_interrupted_install(self):
        def fail_final_config_write(command, data=None):
            if data == NATIVE:
                raise subprocess.CalledProcessError(1, "mock device write")
            return self.private(command, data)

        with patch.object(window, "private", fail_final_config_write):
            with self.assertRaises(subprocess.CalledProcessError):
                window.install()
        self.assertEqual(self.window_config.read_bytes(), ORIGINAL)
        window.install()
        self.assertEqual(self.window_config.read_bytes(), NATIVE)
        window.restore()
        self.assert_dlls(self.stocks)

    def test_install_and_restore_reject_foreign_dll_on_device(self):
        foreign = b"MZforeign on device"
        target = self.targets["d3d12core.dll"]
        target.write_bytes(foreign)
        with self.assertRaises(subprocess.CalledProcessError):
            window.install()
        self.assert_dlls(self.stocks | {target.name: foreign})
        self.assertEqual(self.window_config.read_bytes(), ORIGINAL)
        self.assertFalse(self.entry.exists())

        target.write_bytes(self.stocks[target.name])
        window.install()
        target.write_bytes(foreign)
        with self.assertRaises(subprocess.CalledProcessError):
            window.restore()
        self.assert_dlls(self.alternates | {target.name: foreign})
        self.assertEqual(self.window_config.read_bytes(), NATIVE)
        self.assertEqual(self.entry.read_bytes(), NATIVE_DESKTOP)

    def test_reject_foreign_local_build_artifact(self):
        rejected = {
            "d3d12core.dll": b"MZforeign host artifact",
            "mfmediaengine.dll": b"MZ".ljust(64) + b"Queued session shutdown.\n\0",
        }
        for name, foreign in rejected.items():
            with self.subTest(library=name):
                self.artifacts[name].write_bytes(foreign)
                with self.assertRaises(ValueError):
                    window.install()
                self.assert_dlls(self.stocks)
                self.assertEqual(self.window_config.read_bytes(), ORIGINAL)
                self.assertFalse(self.entry.exists())
                self.artifacts[name].write_bytes(self.builds[name])

    def test_next_install_backs_up_updated_baseline(self):
        window.install()
        window.restore()
        updated = ORIGINAL.replace(b"LoDFactor 1.450000", b"LoDFactor 1.750000")
        self.window_config.write_bytes(updated)
        window.install()
        window.restore()
        self.assertEqual(self.window_config.read_bytes(), updated)


if __name__ == "__main__":
    unittest.main()
