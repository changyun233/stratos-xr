"""The V41 experiment is restricted to individual shortcuts."""
import argparse
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import phase1, turnip
from tests.test_phase1 import LocalContainer


class DriverTest(unittest.TestCase):
    def test_driver_choice_is_opt_in(self):
        parser = argparse.ArgumentParser()
        turnip.add_driver_options(parser)
        self.assertIsNone(parser.parse_args([]).turnip_v41)
        self.assertEqual(parser.parse_args(["--turnip-v41"]).turnip_v41, "standard")
        self.assertEqual(parser.parse_args(["--turnip-v41-patched"]).turnip_v41, "patched")
        with self.assertRaisesRegex(ValueError, "Unknown Turnip"):
            turnip.select_v41(None, b"", "../unknown")

    def test_verified_install_without_overwriting_v37(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = LocalContainer(root)
            p.home = "prefix"
            run = p.private
            p.private = lambda cmd, data=None: run(f"cd {root}; {cmd}", data)
            archive = root / "driver.zip"
            drivers = root / "files/imagefs/contents/adrenotools"
            stock = drivers / "adrenotools-Turnip_Gen8_V37"
            stock.mkdir(parents=True)
            sha = hashlib.sha256(b"base").hexdigest()
            manifest = {"libvulkan_freedreno.so": sha, "meta.json": sha}
            for name in manifest:
                (stock / name).write_bytes(b"base")
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("libvulkan_freedreno.so", b"test")
                z.writestr("meta.json", '{"libraryName":"libvulkan_freedreno.so"}')
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            entry = phase1.shortcut(3, True)
            self.assertNotIn(b"wrapperGraphicsDriverVersion", entry)
            with patch.multiple(turnip, V37_FILES=manifest, ARCHIVE=archive, DIGEST=digest):
                first = turnip.select_v41(p, entry)
                self.assertEqual(first, turnip.select_v41(p, entry))
                self.assertIn(b"wrapperGraphicsDriverVersion=stratos-Turnip_Gen8_V41", first)
                # A locally renamed standard archive must not pass the patched pin.
                (root / "Turnip_Gen8_V41_patched.zip").write_bytes(archive.read_bytes())
                with self.assertRaisesRegex(ValueError, "archive"):
                    turnip.select_v41(p, entry, "patched")
                for name in manifest:
                    self.assertEqual((stock / name).read_bytes(), b"base")
                    backup = root / p.home / ".stratos-arm64ec/turnip-v37" / name
                    self.assertEqual(backup.read_bytes(), b"base")
                (drivers / turnip.V41 / "meta.json").write_bytes(b"unknown")
                with self.assertRaisesRegex(ValueError, "application storage"):
                    turnip.select_v41(p, entry)
                archive.write_bytes(b"bad")
                with self.assertRaisesRegex(ValueError, "archive"):
                    turnip.select_v41(p, entry)
