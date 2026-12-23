import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StratosXrBridgeTest(unittest.TestCase):
    def test_manifest_and_artifacts_exist(self):
        out = ROOT / "build/xr-bridge"
        dll = out / "aarch64-windows/stratos_xr.dll"
        so = out / "aarch64-unix/stratos_xr.so"
        manifest = out / "stratos_xr.json"
        self.assertTrue(dll.is_file(), f"Missing {dll}")
        self.assertTrue(so.is_file(), f"Missing {so}")
        data = dll.read_bytes()
        self.assertEqual(data[:2], b"MZ")
        self.assertEqual(data[64:81], b"Wine builtin DLL\0")
        doc = json.loads(manifest.read_text())
        self.assertEqual(doc["file_format_version"], "1.0.0")
        self.assertTrue(doc["runtime"]["library_path"].endswith("stratos_xr.dll"))

    def test_direct_v3_header_has_no_ambiguous_types(self):
        hdr = (ROOT / "bridge/wxr_direct_v3.h").read_text()
        self.assertIn("WXR_DIRECT_V3_VERSION     3u", hdr)
        self.assertIn("WXR_DIRECT_V3_MAX_VIEWS   4u", hdr)
        self.assertIn("STRATOS_XR_GAZE_MAGIC 0x53585247u", hdr)
        self.assertIn("_Static_assert(sizeof(struct wxr_v3_frame) == 784", hdr)
