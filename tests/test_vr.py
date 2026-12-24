from contextlib import redirect_stdout
import io
import struct
import unittest
from unittest.mock import patch

from scripts import vfs_times, vr, vr_profile


CONFIG = b"""Version 66
{Video
    PrimaryScaling 1.000000
    PrimaryScalingVR 1.000000
    DynamicSettingsVR 0
    TargetFrameRateVR 30
    AntiAliasingVR TAA
}
{Graphics
    Preset Low
    {Texture
        Quality 3
    }
    {Terrain
        LoDFactor 0.250000
    }
    {SSR
        Enabled 0
    }
    {SSAO
        Enabled 0
    }
}
{GraphicsVR
    Preset VRMedium
    {Texture
        Quality 2
    }
    {Terrain
        LoDFactor 0.500000
    }
    {SSR
        Enabled 1
    }
    {SSAO
        Enabled 1
    }
    {Other
        Keep 45
    }
}
InstalledPackagesPath "C:/unchanged path"
"""

REPORT = """XR submit frames=150 views=2 fps=70.23 p50=13.89ms
ending test
[SimXR] blitD3D12ToPreview: Copied L[0] R[0] to backbuffer 0
[SimXR] xrDestroyInstance: SUCCESS
total=345 n=345 ms=5010.0 fps=68.86
"""


class VRTest(unittest.TestCase):
    def test_cache_header_without_shader_payload(self):
        header = bytearray(72)
        header[:4] = b"VKS\x04"
        struct.pack_into("<II", header, 64, 128, 0)
        self.assertIn("SPIR-V entry present", vr.cache_type(header, 200))
        self.assertIn("incomplete", vr.cache_type(header, 199))
        self.assertIn("incomplete", vr.cache_type(header[:12], 12))
        self.assertIn("no complete", vr.cache_type(header[:48], 48))
        header[68] = 2
        self.assertIn("unconfirmed", vr.cache_type(header, 200))
        header[32] = 1
        self.assertIn("identifiers", vr.cache_type(header, 200))
        header[3] = 3
        self.assertEqual(vr.cache_type(header, 200), "unknown format")

    def test_mount_timings(self):
        def stage(key, field, secs):
            return f"[t] Command list '{key}' {field} took  {secs:.4f} seconds\r\n"

        log = "".join(stage("init", f, 1) for f in vfs_times.FIELDS)
        mount = "".join(stage("mount", f, n) for f, n in zip(vfs_times.FIELDS, [367, 2, 33, 402]))
        self.assertEqual(vfs_times.last_complete(log + mount)["in total"], 402.0)
        with self.assertRaisesRegex(ValueError, "stage counts"):
            vfs_times.compare(log + mount, log)
        host, pico = vfs_times.compare(log + mount, log + mount.replace("mount", "other"))
        self.assertEqual(host, pico)
        with self.assertRaises(ValueError):
            vfs_times.last_complete(log + stage("mount", "main execution", 367))
        with self.assertRaises(ValueError):
            vfs_times.last_complete(mount.replace("mount", "other", 1))
        with self.assertRaises(ValueError):
            vfs_times.last_complete("unrelated data")

    def test_profile(self):
        for raw in (CONFIG, CONFIG.replace(b"\n", b"\r\n")):
            profile = vr_profile.low_profile(raw)
            self.assertEqual(vr_profile.low_profile(profile), profile)
            self.assertEqual(raw.split(b"{Graphics")[1], profile.split(b"{Graphics")[1])
            self.assertEqual(raw.splitlines(keepends=True)[-1], profile.splitlines(keepends=True)[-1])
            self.assertIn(b"PrimaryScalingVR 0.750000", profile)
            self.assertIn(b"PrimaryScaling 1.000000", profile)
            self.assertIn(b"TargetFrameRateVR 36", profile)
            self.assertIn(b"Keep 45", profile)
            self.assertEqual(profile.count(b"Quality 3"), 2)
            self.assertNotIn(b"Enabled 1", profile)

    def test_refuse_unexpected_profile(self):
        for variant in (CONFIG.replace(b"66", b"67"), CONFIG.replace(b"Preset Low", b"Preset High"),
                        CONFIG.replace(b"GraphicsVR", b"GraphicsOther"), CONFIG[:-80],
                        CONFIG.replace(b"DynamicSettingsVR 0", b"DynamicSettingsVR 0\n DynamicSettingsVR 1")):
            with self.assertRaises(ValueError):
                vr_profile.low_profile(variant)

    def test_light_mirror_is_explicit(self):
        source = CONFIG.replace(b"{Video", b"{Video\n    TargetFrameRate 30\n    HDR10 1")
        self.assertIn(b"HDR10 1", vr_profile.low_profile(source))
        mirror = vr_profile.low_profile(source, light_mirror=True)
        for value in (b"PrimaryScaling 0.700000", b"HDR10 0", b"TargetFrameRate 24",
                      b"TargetFrameRateVR 36", b"PrimaryScalingVR 0.750000"):
            self.assertIn(value, mirror)
        with self.assertRaises(ValueError):
            vr_profile.low_profile(CONFIG, light_mirror=True)

    def test_quad_10x_profile(self):
        blocks = (
            b"    {VolumetricClouds\n        Enabled 1\n        Quality 2\n    }\n"
            b"    {OffscreenTerrainPreCaching\n        Enabled 1\n        Quality 2\n    }\n"
        )
        source = (
            CONFIG
            .replace(
                b"{Video",
                b"{Video\n    TargetFrameRate 30\n    HDR10 1\n"
                b"    FSRModeVR QUALITY\n    FoveatedRendering 0\n    FoveatedRenderingScale 0.700000",
            )
            .replace(b"}\n{GraphicsVR", blocks + b"}\n{GraphicsVR")
            .replace(b"}\nInstalledPackagesPath", blocks + b"}\nInstalledPackagesPath")
        )
        out = vr_profile.low_profile(source, quad_10x=True, target_fps_vr=18)
        self.assertEqual(vr_profile.low_profile(out, quad_10x=True, target_fps_vr=18), out)
        for expected in (
            b"FoveatedRendering 1",
            b"FoveatedRenderingScale 0.500000",
            b"AntiAliasingVR TAA",
            b"PrimaryScalingVR 0.670000",
            b"PrimaryScaling 0.700000",
            b"TargetFrameRate 24",
            b"TargetFrameRateVR 18",
            b"HDR10 0",
            b"Keep 45",
            b"Enabled 1",
        ):
            self.assertIn(expected, out)
        self.assertNotIn(b"Quality 2", out)
        self.assertEqual(len(vr_profile.quad_settings(out)), 4)
        for settings in vr_profile.quad_settings(out).values():
            self.assertEqual(settings, {b"Enabled": 1, b"Quality": 0})
        check = io.StringIO()
        with patch("sys.argv", ["vr_profile.py", "check", "--quad-10x"]), \
                patch.object(vr_profile.subprocess, "check_output", return_value=source) as device, \
                redirect_stdout(check):
            vr_profile.main()
        device.assert_called_once()
        self.assertIn('cat "$cfg"', device.call_args.args[0][-1])
        self.assertEqual(check.getvalue().splitlines(), [
            f"{scope}/{block} Enabled 1 -> 1, Quality 2 -> 0"
            for scope in ("Graphics", "GraphicsVR")
            for block in ("VolumetricClouds", "OffscreenTerrainPreCaching")
        ] + ["Profile compatible. No writes."])
        with self.assertRaises(ValueError):
            vr_profile.low_profile(source, quad_10x=True, target_fps_vr=10)

        cloud_field = b"{VolumetricClouds\n        Enabled 1\n"
        for modified, issue in (
            (source.replace(cloud_field, cloud_field.replace(b"1", b"0"), 1),
             "Graphics/VolumetricClouds Enabled is 0"),
            (cloud_field.replace(b"1", b"0").join(source.rsplit(cloud_field, 1)),
             "GraphicsVR/VolumetricClouds Enabled is 0"),
            (source.replace(blocks, b"", 1), "Missing quad setting block Graphics/VolumetricClouds"),
            (source.replace(blocks, blocks + blocks, 1), "Duplicate quad setting block Graphics/VolumetricClouds"),
            (source.replace(cloud_field, b"{VolumetricClouds\n", 1),
             "Missing quad setting Graphics/VolumetricClouds/Enabled"),
            (source.replace(cloud_field, cloud_field + b"        Enabled 1\n", 1),
             "Duplicate quad setting Graphics/VolumetricClouds/Enabled"),
            (source.replace(cloud_field, cloud_field.replace(b"1", b"unknown"), 1),
             "Expected integer for quad setting Graphics/VolumetricClouds/Enabled"),
        ):
            with self.subTest(issue=issue), self.assertRaisesRegex(ValueError, issue):
                vr_profile.low_profile(modified, quad_10x=True)
            vr_profile.low_profile(modified)

    def test_only_fixed_probes(self):
        for name in ("hello", "handshake"):
            data = vr.packet(name)
            op, size, exe, args = struct.unpack_from("<BIII", data)
            self.assertEqual(op, 2)
            self.assertLessEqual(len(data), 64)
            self.assertEqual(size, len(data) - 5)
            self.assertEqual(len(data), 13 + exe + args)
            self.assertEqual(data[13 + exe:], b"-g D3D12" if name == "hello" else b"")
        with self.assertRaises(KeyError):
            vr.packet("custom")

    def test_verify_projection_only(self):
        self.assertTrue(vr.verify(REPORT))
        for token in ("ending test", "blitD3D12ToPreview: Copied", "xrDestroyInstance: SUCCESS",
                      "total=345", "frames=150", "views=2", "fps=70.23"):
            self.assertFalse(vr.verify(REPORT.replace(token, "missing")))
        self.assertFalse(vr.verify(REPORT.replace("frames=150", "frames=1")))
        self.assertFalse(vr.verify(REPORT.replace("fps=70.23", "fps=0.0")))

    def test_measure_weights_by_elapsed_time(self):
        first = "total=121 n=100 ms=5000.00 fps=20.00 over36=100\n"
        second = "total=521 n=400 ms=8000.00 fps=50.00 over36=0\n"
        self.assertIn("38.46 FPS, 20.0%", vr.summary(first + second))
        measured = first.replace(" over36", " endMean=10.00 over36") + second.replace(
            " over36", " endMean=5.00 over36")
        self.assertIn("mean 26.00 ms, xrEndFrame mean 6.00 ms", vr.summary(measured))
        self.assertNotIn("xrEndFrame", vr.summary(first + second))
        with self.assertRaises(ValueError):
            vr.summary(first + second[:25])
        self.assertIn("Waiting", vr.summary("begin viewConfig=2"))
        with self.assertRaises(ValueError):
            vr.summary(first + first)
        with self.assertRaises(ValueError):
            vr.summary(first.replace("over36=100", "over36=101"))
