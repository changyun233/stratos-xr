import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import vr

ROOT = Path(__file__).resolve().parent.parent


class TestVrTrack2(unittest.TestCase):
    def test_verify_real_track2_artifacts_and_pinned_sha256s(self):
        digests = vr.verify_track2_artifacts()
        self.assertEqual(set(digests), set(vr.TRACK2_PINNED_SHA256))
        for name, expected in vr.TRACK2_PINNED_SHA256.items():
            self.assertEqual(digests[name], expected, f"SHA-256 mismatch for {name}")

    def test_verify_rejects_bad_sha_and_missing_stamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            dll = t / "stratos_xr.dll"
            dll.write_bytes(b"MZ" + b"\x00" * 128)
            with self.assertRaises(ValueError):
                vr.verify_track2_artifacts({"stratos_xr.dll": dll})

            dll.write_bytes(b"MZ" + b"\x00" * 62 + b"Wine builtin DLL\0" + b"\x00" * 64)
            with self.assertRaises(ValueError):
                vr.verify_track2_artifacts({"stratos_xr.dll": dll}, {"stratos_xr.dll": "0" * 64})

    def test_track2_env_modes(self):
        for name, code in vr.SR_MODES.items():
            env = vr.track2_env(sr_mode=name, interp_mode="ptw-depth", remote_ahb_so="/x/libahb.so")
            self.assertEqual(env["STRATOS_XR_AHB"], "1")
            self.assertEqual(env["STRATOS_XR_SR_MODE"], str(code))
            self.assertEqual(env["STRATOS_XR_INTERP_MODE"], "0")
            self.assertNotIn("STRATOS_XR_SPACEWARP", env)
            self.assertEqual(env["LD_PRELOAD"], "/x/libahb.so")
            self.assertEqual(env["XR_RUNTIME_JSON"], vr.STRATOS_XR_JSON)

        appsw = vr.track2_env(sr_mode="sgsr1", interp_mode="qcom-appsw")
        self.assertEqual(appsw["STRATOS_XR_INTERP_MODE"], "1")
        self.assertEqual(appsw["STRATOS_XR_SPACEWARP"], "1")

        with self.assertRaises(ValueError):
            vr.track2_env(sr_mode="unknown")
        with self.assertRaises(ValueError):
            vr.track2_env(interp_mode="unknown")

    def test_restore_and_runtime_whitelist_support_stratos_xr(self):
        self.assertIn('stratos_xr=\'C:\\stratos-xr\\vr\\stratos_xr.json\'', vr.WINE)
        self.assertIn('"$stratos_xr"', vr.WINE)
        self.assertIn("d3d12core.stock", vr.RESTORE)

    def test_pure_vr_stratos_browser_patch_and_bridge_readme(self):
        patch_txt = (ROOT / "patches/winlatorxr/pico-exclusive-prime.patch").read_text()
        self.assertIn("this instanceof com.winlator.xr.XrActivity", patch_txt)
        self.assertIn("STRATOS_XBOX_OAUTH_CALLBACK_PORT", patch_txt)

        readme = (ROOT / "bridge/README.md").read_text()
        for token in (
            "build-vkd3d-ahb.sh",
            "build-turnip-ahb-enabler.sh",
            "build-stratos-xr-bridge.sh",
            "build-pico.sh --quad-xr --native-only",
            "STRATOS_XR_AHB",
            "STRATOS_XR_SPACEWARP",
            "WXR_DIRECT_V3",
        ):
            self.assertIn(token, readme)

    def test_manifest_loads_stratos_xr_as_system32_builtin(self):
        manifest = json.loads((ROOT / "build/xr-bridge/stratos_xr.json").read_text())
        self.assertEqual(manifest["runtime"]["library_path"], "C:\\windows\\system32\\stratos_xr.dll")
        self.assertIn("C:\\\\windows\\\\system32\\\\stratos_xr.dll", (ROOT / "scripts/build-stratos-xr-bridge.sh").read_text())

    def test_builtin_staging_registry_and_restore_are_reversible(self):
        for needle in ("lib/wine/aarch64-windows/stratos_xr.dll", "lib/wine/aarch64-unix/stratos_xr.so",
                       "drive_c/windows/system32/stratos_xr.dll", ".stratos-xr-had-builtin-pe-proton",
                       ".stratos-xr-had-builtin-unix-proton", ".stratos-xr-had-builtin-pe-system32"):
            self.assertIn(needle, vr.TRACK2_BUILTINS)
            if needle.startswith(".stratos"):
                self.assertIn(needle, vr.RESTORE)
        self.assertIn("/v stratos_xr /t REG_SZ /d builtin", vr.TRACK2_REGISTRY)
        self.assertIn("AppDefaults\\hello_xr.exe\\DllOverrides", vr.TRACK2_REGISTRY)
        self.assertIn("delete", vr.RESTORE)
        self.assertIn("stratos_xr", vr.RESTORE)
        self.assertIn("d3d12core.stock", vr.RESTORE)
        # d: remapping must happen in a subshell so later relative paths keep working.
        self.assertIn("(\ncd .wine/dosdevices", vr.RESTORE)

    def test_prepare_track2_stages_builtins_and_registers_runtime(self):
        calls = []

        def fake_device(command, data=None):
            calls.append((command, data))
            return "/data/x/files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr/vr/libstratos_turnip_ahb.so\n"

        with patch.object(vr, "device", side_effect=fake_device), \
             patch.object(vr, "verify_track2_artifacts",
                          return_value={k: "0" * 64 for k in vr.TRACK2_ARTIFACTS}), \
             patch.object(Path, "read_bytes", return_value=b"X"), \
             patch("builtins.print") as out:
            vr.prepare_track2("sgsr1", "ptw-depth")
        scripts = "\n".join(c for c, _ in calls)
        self.assertIn(vr.TRACK2_BUILTINS.strip().splitlines()[0], scripts)
        self.assertIn("/v stratos_xr", scripts)
        self.assertIn("hello_xr.exe", scripts)
        payload = json.loads(out.call_args.args[0])
        self.assertTrue(payload["env"]["LD_PRELOAD"].endswith("/vr/libstratos_turnip_ahb.so"))
        self.assertEqual(payload["env"]["STRATOS_XR_AHB"], "1")

    def test_verify_stratos_hello_needs_frames_and_clean_destroy(self):
        good_report = "ending test\nxrDestroyInstance: SUCCESS\n"
        self.assertTrue(vr.verify_stratos(good_report, "StratosXR frames=12 views=4\nStratosXR frames=180 views=4\n"))
        self.assertFalse(vr.verify_stratos(good_report, "StratosXR frames=149 views=4\n"))
        self.assertFalse(vr.verify_stratos("xrDestroyInstance: SUCCESS", "StratosXR frames=300\n"))
        self.assertFalse(vr.verify_stratos(good_report, ""))
        # The legacy openxr_wxr.log marker is not required for StratosXR.
        self.assertNotIn("blitD3D12ToPreview", good_report)

    def test_hello_stratos_ahb_dispatches_to_new_runner(self):
        with patch.object(vr, "run_stratos_hello") as new, patch.object(vr, "run") as legacy, \
             patch("sys.argv", ["vr.py", "hello", "--stratos-ahb"]):
            vr.main()
        new.assert_called_once()
        legacy.assert_not_called()
        with patch.object(vr, "run_stratos_hello") as new, patch.object(vr, "run") as legacy, \
             patch("sys.argv", ["vr.py", "hello"]):
            vr.main()
        legacy.assert_called_once_with("hello")
        new.assert_not_called()

    def test_quad_xr_native_libxr_outputs_and_symbols(self):
        native_dir = ROOT / "build/wxr-quad-xr/native-build-arm64"
        libxr = native_dir / "libxr.so"
        if not libxr.is_file():
            self.skipTest("Run ./scripts/build-pico.sh --quad-xr --native-only first")
        data = libxr.read_bytes()
        self.assertEqual(data[:4], b"\x7fELF")
        self.assertEqual(data[4], 2)  # ELFCLASS64
        self.assertEqual(int.from_bytes(data[18:20], "little"), 183)  # EM_AARCH64

        llvm_nm = (
            ROOT
            / "build/android-sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-nm"
        )
        syms = subprocess.check_output([str(llvm_nm), "-g", "--defined-only", str(libxr)], text=True)
        for sym in (
            "stratos_prime_pin_apply",
            "stratos_find_msfs_tids",
            "stratos_find_wine_msfs_pid",
        ):
            self.assertIn(sym, syms)
        self.assertTrue((native_dir / "libwinlator.so").is_file())
        jni_dir = ROOT / "build/wxr-quad-xr/app/src/main/cpp/jniLibs/arm64-v8a"
        self.assertTrue((jni_dir / "libmap_merge_shim.so").is_file())
        self.assertTrue((jni_dir / "libevshim.so").is_file())


if __name__ == "__main__":
    unittest.main()
