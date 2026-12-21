#!/usr/bin/env python3
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from zlib import crc32


SOURCES = Path(__file__).resolve().parent


class HardwareHarnessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.folder = Path(temporary.name)
        cls.runner = cls.folder / "mock-harness"
        subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Wconversion", "-Werror",
                        SOURCES / "test-hwcodec.c", SOURCES / "test-hwcodec-mock.c", "-o", cls.runner], check=True)

    def fixture(self, width, height):
        order = []
        for gop in (0, 16):
            order.append(gop)
            for i in range(gop + 1, gop + 16, 3):
                order.extend((i + 2, i, i + 1))
        y_size = width * height
        crc = (crc32(bytes(y_size)), crc32(bytes(y_size // 4)), crc32(bytes(y_size // 4)))
        color_range = 1 if width == 1920 else 2
        lines = ["STRATOS-H264-1", f"{width} {height} 32 16 1 {color_range} 3"]
        lines.extend(f"{i * 5} 5 {pts * 1000} {(i - 2) * 1000} {int(i % 16 == 0)}" for i, pts in enumerate(order))
        lines.extend(f"{i * 1000} " + " ".join(f"{value:08x}" for value in crc) for i in range(32))
        manifest = self.folder / "mock.fixture"
        payload = self.folder / "mock.h264"
        manifest.write_text("\n".join(lines) + "\n", encoding="ascii")
        payload.write_bytes(b"\0\0\0\1\x65" * 32)
        return manifest, payload

    def test_harness_validates_both_linear_plane_orderings_and_runs_seek(self):
        for width, height, color_format in ((1280, 720, 19), (1920, 1080, 21)):
            with self.subTest(width=width):
                result = subprocess.run([self.runner, *self.fixture(width, height)], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["verdict"], "pass")
                self.assertEqual(report["color_format"], color_format)
                self.assertEqual(report["full_crc_frames"], 32)
                self.assertEqual(report["seek_crc_frames"], 16)
                self.assertEqual(report["benchmark_frames"], 96)
                self.assertEqual(report["crop"], [0, 0, width - 1, height - 1])
                self.assertEqual(report["slice_height"], height)
                if width == 1280:
                    self.assertEqual(report["source_crop"], [32, 8, 1311, 727])
                    self.assertEqual(report["coded_height"], 720)
                    self.assertEqual((report["source_coded_width"], report["source_coded_height"]), (1344, 736))

    def test_harness_rejects_bad_crc_pts_component_and_stale_flush(self):
        fixture = self.fixture(1280, 720)
        faults = {"pixels": "CRC differs", "pts": "presentation timestamp", "component": "unexpected decoder",
                  "stale": "queued output after flush"}
        for fault, error in faults.items():
            with self.subTest(fault=fault):
                result = subprocess.run([self.runner, *fixture], capture_output=True, text=True, timeout=10,
                                        env=os.environ | {"HWCODEC_TEST_FAULT": fault})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(error, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_harness_reports_unverified_color_and_hardware_availability(self):
        fixture = self.fixture(1280, 720)
        incomplete = subprocess.run([self.runner, *fixture], capture_output=True, text=True, timeout=10,
                                    env=os.environ | {"HWCODEC_TEST_FAULT": "color-missing"})
        self.assertEqual(incomplete.returncode, 2, incomplete.stderr)
        self.assertEqual(json.loads(incomplete.stdout)["verdict"], "unverified-color")
        unavailable = subprocess.run([self.runner, *fixture], capture_output=True, text=True, timeout=10,
                                     env=os.environ | {"HWCODEC_TEST_FAULT": "unavailable"})
        self.assertEqual(unavailable.returncode, 2)
        self.assertIn("required hardware decoder unavailable", unavailable.stderr)
        self.assertEqual(unavailable.stdout, "")


if __name__ == "__main__":
    unittest.main()
