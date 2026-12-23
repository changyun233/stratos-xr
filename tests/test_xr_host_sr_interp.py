import pathlib
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestXrHostSrInterp(unittest.TestCase):
    def test_files_present(self):
        expected = [
            "tools/xr_host/stratos_quad_sgsr1.h",
            "tools/xr_host/stratos_quad_sgsr1.c",
            "tools/xr_host/qcom_blockmatch_mv.comp",
            "tools/xr_host/qcom_blockmatch_mv_spv.h",
            "tools/xr_host/qcom_spacewarp_mv.h",
            "tools/xr_host/qcom_spacewarp_mv.c",
            "tools/xr_host/qcom_blockmatch_probe.c",
            "patches/winlatorxr/pico-quad-sr-depth.patch",
        ]
        for rel in expected:
            self.assertTrue((ROOT / rel).is_file(), f"missing {rel}")

    def test_patch_uses_v3_and_required_extensions(self):
        patch = (ROOT / "patches/winlatorxr/pico-quad-sr-depth.patch").read_text()
        for needle in [
            "wxr_direct_v3.h",
            "stratos_quad_sgsr1.c",
            "qcom_spacewarp_mv.c",
            "XR_KHR_COMPOSITION_LAYER_DEPTH_EXTENSION_NAME",
            "XR_EXT_EYE_GAZE_INTERACTION_EXTENSION_NAME",
            "XR_FB_SPACE_WARP_EXTENSION_NAME",
            "WXR_DIRECT_V3_WELCOME",
            "WXR_DIRECT_V3_RELEASE",
            "XrDirectBuildQuadLayers",
            "stratos_pico_sanitize_layer_settings",
            "stratos_eye_gaze_set",
            "stratos_eye_gaze_pose",
            "/interaction_profiles/ext/eye_gaze_interaction",
            "/user/eyes_ext/input/gaze_ext/pose",
            "XrEngineUpdateGazeShm",
        ]:
            self.assertIn(needle, patch)

    def test_single_attach_call_with_gaze_set(self):
        patch = (ROOT / "patches/winlatorxr/pico-quad-sr-depth.patch").read_text()
        added = [l[1:] for l in patch.splitlines() if l.startswith("+") and not l.startswith("+++")]
        # The gaze set must ride in the input module's one attach, never a second attach call.
        self.assertEqual(sum("xrAttachSessionActionSets(" in l for l in added), 0)
        self.assertTrue(any("attach_sets[attach_info.countActionSets++] = XrEngineEyeGazeActionSet()" in l for l in added))

    def test_shell_suite_passes(self):
        r = subprocess.run(
            ["bash", str(ROOT / "tests/test-xr-host-sr-interp.sh")],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        self.assertEqual(r.returncode, 0, r.stdout + "\n" + r.stderr)
        self.assertIn("SPIRV_HEADER_SYNC PASS", r.stdout)
        self.assertIn("XR_HOST_SR_INTERP_UNIT PASS", r.stdout)
        self.assertIn("TEST_XR_HOST_SR_INTERP PASS", r.stdout)


if __name__ == "__main__":
    unittest.main()
