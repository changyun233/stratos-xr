import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import window_fex as fex

REPO_ROOT = Path(__file__).resolve().parents[1]
ARM64EC_MACHINE = 0xA641


def pe_machine(data: bytes) -> int:
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe_offset:pe_offset + 4] == b"PE\0\0"
    return struct.unpack_from("<H", data, pe_offset + 4)[0]


class Oryon10xFexTest(unittest.TestCase):
    def test_oryon_gen3_config_profile(self):
        cfg = json.loads((REPO_ROOT / "configs/fex-oryon-gen3.json").read_text())
        self.assertEqual(cfg["Config"], {
            "Multiblock": "1",
            "MaxInst": "500",
            "TSOEnabled": "0",
            "VectorTSOEnabled": "0",
            "MemcpySetTSOEnabled": "0",
            "HalfBarrierTSOEnabled": "0",
            "VolatileMetadata": "1",
            "X87ReducedPrecision": "0",
            "SMCChecks": "mtrack",
            "DiskCache": "1",
        })

    def test_patches_present_and_well_formed(self):
        sve_patch = (REPO_ROOT / "patches/fex/oryon-sve128-nogather.patch").read_text()
        self.assertIn("HostFeatures.SupportsSVE128 = Features.Supports(::FEX::CPUFeatures::Feature::SVE2);", sve_patch)
        self.assertIn("const bool SupportsSVELoad = HostSupportsSVE256 &&", sve_patch)
        self.assertIn("HostSupportsSVE256 && (OffsetScale == 1 || OffsetScale == 4)", sve_patch)

        aot_patch = (REPO_ROOT / "patches/fex/aot-bionic-fixes.patch").read_text()
        self.assertIn("ComputeCodeCacheConfigId", aot_patch)
        self.assertIn("SECTION_MAP_READ", aot_patch)
        self.assertIn("PAGE_READONLY", aot_patch)
        image_tracker_added = [
            line for line in aot_patch.split("+++ b/Source/Tools")[0].splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ]
        self.assertFalse(any("PAGE_EXECUTE_READ" in line for line in image_tracker_added))
        self.assertIn("replace_filename(NewExecName)", aot_patch)

        vol_patch = (REPO_ROOT / "patches/fex/extended-volatile-metadata-fix.patch").read_text()
        self.assertIn("std::shared_mutex ForceTSOMutex;", vol_patch)
        self.assertIn("BlockInForceTSOValidRange = true;", vol_patch)
        self.assertIn("DecodedInfo->Flags & X86Tables::DecodeFlags::FLAG_FORCE_TSO", vol_patch)

        script = (REPO_ROOT / "scripts/build-window-fex.sh").read_text()
        self.assertIn("oryon-10x)", script)
        self.assertIn("extended-volatile-metadata-fix.patch", script)
        for p in ("arm64ec-foz-view.patch", "block-links-lifetime.patch", "window-profile-stats.patch",
                  "window-profile-causes.patch", "window-private-exec-pages.patch",
                  "oryon-sve128-nogather.patch", "aot-bionic-fixes.patch"):
            self.assertIn(p, script)

    def test_built_oryon_10x_artifacts_headers_stamps_and_sha256(self):
        build_dir = REPO_ROOT / "build" / fex.ORYON_10X_BUILD
        self.assertTrue(build_dir.is_dir(), "build/oryon-10x-current must exist")

        dll_path = build_dir / fex.BINARY
        dll = dll_path.read_bytes()
        self.assertTrue(dll.startswith(b"MZ"))
        # ARM64EC PE headers store AMD64 (0x8664) for Windows/Wine loader compat; verify llvm-readobj reports ARM64EC (0xA641).
        self.assertEqual(pe_machine(dll), 0x8664)
        self.assertEqual(dll[64:81], b"Wine builtin DLL\0")
        self.assertEqual(hashlib.sha256(dll).hexdigest(), fex.ORYON_10X_SHA256)
        self.assertIn(b"SetSnapshotMapper", dll)
        self.assertIn(fex.PROFILE_ENV + b"\0", dll)
        self.assertIn(fex.EXEC_ENV + b"\0", dll)
        self.assertIn(b"ComputeCodeCacheConfigId", dll)
        self.assertIn(b"LoadAOTImages", dll)

        foc_path = build_dir / fex.ORYON_10X_FOC_BINARY
        foc = foc_path.read_bytes()
        self.assertTrue(foc.startswith(b"MZ"))
        self.assertEqual(pe_machine(foc), 0x8664)
        self.assertEqual(foc[64:81], b"Wine builtin DLL\0")
        self.assertEqual(hashlib.sha256(foc).hexdigest(), fex.ORYON_10X_FOC_SHA256)

        readobj = REPO_ROOT / "build/fibers/toolchain/bin/llvm-readobj"
        if readobj.is_file():
            out = subprocess.check_output([str(readobj), "--file-headers", str(dll_path), str(foc_path)], text=True)
            self.assertEqual(out.count("IMAGE_FILE_MACHINE_ARM64EC (0xA641)"), 2)

        ninja_text = (build_dir / "fexbuild/build.ninja").read_text()
        self.assertIn("-mtune=oryon-1", ninja_text)

        # Verify window_fex.lifetime_binary validates the real built DLL cleanly
        self.assertEqual(fex.lifetime_binary("oryon-10x"), dll)

        vol_dir = REPO_ROOT / "build" / fex.ORYON_VOL_BUILD
        if vol_dir.is_dir():
            vol_dll = (vol_dir / fex.BINARY).read_bytes()
            self.assertEqual(vol_dll[64:81], b"Wine builtin DLL\0")
            self.assertEqual(hashlib.sha256(vol_dll).hexdigest(), fex.ORYON_VOL_SHA256)
            self.assertEqual(fex.lifetime_binary("oryon-vol"), vol_dll)

    def test_window_fex_oryon_10x_install_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / fex.TARGET
            target.parent.mkdir(parents=True)
            target.write_bytes(b"original")

            view = b"MZ".ljust(64) + b"Wine builtin DLL\0SetSnapshotMapper"
            lifetime = view + b"Lifetime"
            oryon = lifetime + fex.PROFILE_ENV + b"\0" + fex.EXEC_ENV + b"\0"
            recycled = oryon + b"recycle"
            for rel, data in (
                (Path("build/fibers/current") / fex.BINARY, b"original"),
                (Path("build/fibers") / fex.BUILDS["view"] / fex.BINARY, view),
                (Path("build/fibers") / fex.LIFETIME_BUILD / fex.BINARY, lifetime),
                (Path("build") / fex.ORYON_10X_BUILD / fex.BINARY, oryon),
                (Path("build") / fex.ORYON_RECYCLE_BUILD / fex.BINARY, recycled),
            ):
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)

            def shell(cmd, data=None):
                return subprocess.check_output(["sh", "-ec", cmd], cwd=root, input=data)

            with patch.multiple(
                fex,
                private=shell,
                ROOT=root,
                VIEW_SHA256=fex.sha(view),
                LIFETIME_SHA256=fex.sha(lifetime),
                ORYON_10X_SHA256=fex.sha(oryon),
                ORYON_RECYCLE_SHA256=fex.sha(recycled),
            ):
                fex.runtime("install-view")
                # Must refuse direct install-oryon-10x from view (requires lifetime)
                with self.assertRaises(subprocess.CalledProcessError):
                    fex.runtime("install-oryon-10x")
                self.assertEqual(target.read_bytes(), view)

                fex.runtime("install-lifetime")
                fex.runtime("install-oryon-10x")
                fex.check_build("oryon-10x")
                self.assertEqual(target.read_bytes(), oryon)

                # Tampered local binary rejected before touching device
                cand = root / "build" / fex.ORYON_10X_BUILD / fex.BINARY
                cand.write_bytes(oryon + b"tamper")
                with patch.object(fex, "private") as device:
                    with self.assertRaisesRegex(ValueError, "Unexpected oryon-10x emulator"):
                        fex.runtime("install-oryon-10x")
                    device.assert_not_called()

                # Rollback to lifetime works even if local oryon-10x candidate disappears
                cand.unlink()
                fex.runtime("install-lifetime")
                fex.check_build("lifetime")
                self.assertEqual(target.read_bytes(), lifetime)

                fex.runtime("install-oryon-recycle")
                fex.check_build("oryon-recycle")
                self.assertEqual(target.read_bytes(), recycled)
                (root / "build" / fex.ORYON_RECYCLE_BUILD / fex.BINARY).unlink()
                fex.runtime("install-lifetime")
                fex.check_build("lifetime")
                fex.runtime("restore")
                self.assertEqual(target.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()
