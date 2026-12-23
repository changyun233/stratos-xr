import hashlib
from pathlib import Path
import subprocess
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]


class Vkd3dAhbTest(unittest.TestCase):
    def test_patches_exist_and_contain_required_changes(self):
        vkd3d = (REPO_ROOT / "patches/vkd3d-proton/vkd3d-ahb-interop.patch").read_text()
        for token in (
            "VK_ANDROID_external_memory_android_hardware_buffer",
            "VK_EXT_queue_family_foreign",
            "VK_KHR_external_semaphore_fd",
            "VK_KHR_external_memory_fd",
            "vkGetAndroidHardwareBufferPropertiesANDROID",
            "vkGetSemaphoreFdKHR",
            "vkGetMemoryFdKHR",
            "CreationNodeMask = 1",
            "VisibleNodeMask = 1",
        ):
            self.assertIn(token, vkd3d)
        # Ensure no fake zero index lines that break GNU patch
        self.assertNotIn("index 00000000..11111111", vkd3d)

        winevk = (REPO_ROOT / "patches/wine/winevulkan-android-ahb.patch").read_text()
        self.assertIn('-    "VK_KHR_external_memory_fd",', winevk)
        self.assertIn('-    "VK_KHR_external_semaphore_fd",', winevk)
        self.assertIn("VK_ANDROID_external_memory_android_hardware_buffer", winevk)

    def test_artifacts_exist_and_end_to_end_script_passes(self):
        dll = REPO_ROOT / "build/vkd3d-ahb/d3d12core.dll"
        so = REPO_ROOT / "build/turnip-ahb/libstratos_turnip_ahb.so"
        self.assertTrue(dll.is_file(), "build/vkd3d-ahb/d3d12core.dll missing")
        self.assertTrue(so.is_file(), "build/turnip-ahb/libstratos_turnip_ahb.so missing")
        self.assertTrue(dll.read_bytes().startswith(b"MZ"))
        self.assertEqual(so.read_bytes()[:4], b"\x7fELF")
        # Confirm both hashes are well-formed
        self.assertEqual(len(hashlib.sha256(dll.read_bytes()).hexdigest()), 64)
        self.assertEqual(len(hashlib.sha256(so.read_bytes()).hexdigest()), 64)

        res = subprocess.run(
            ["bash", str(REPO_ROOT / "tests/test-vkd3d-ahb.sh")],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertIn("PASS mode=off", res.stdout)
        self.assertIn("PASS mode=on", res.stdout)
        self.assertIn("ALL TRACK 2A CHECKS PASSED", res.stdout)


if __name__ == "__main__":
    unittest.main()
