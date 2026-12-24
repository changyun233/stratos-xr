import unittest
from unittest.mock import patch

from scripts import window_mf_freeze as mf


class FreezeTest(unittest.TestCase):
    def test_activation_checks_pair_and_rejects_conflicts(self):
        fake_sha = "a" * 64
        pair = mf.BACKUPS + "/mf-freeze-" + fake_sha[:16]
        path = b"/data/user/0/com.winlator.cmod/" + pair.encode()
        raw = b"stratosWindow=1\nmapMergeShim=1\nenvVars=KEY=V\n"
        with patch.object(mf, "expected_sha", return_value=fake_sha), \
             patch.object(mf.fex, "private", return_value=path) as check:
            out = mf.activate(raw)
            self.assertEqual(
                out,
                raw[:-1] + b" STRATOS_BOOT_VIDEO_FREEZE=1 STRATOS_MF_POOL=1 WINEDLLPATH=" + path + b"\n",
            )
            self.assertIn(mf.UNIX, check.call_args.args[0])
            self.assertIn(mf.STOCK, check.call_args.args[0])
            for bad in (b"WINEDLLPATH=x", b"STRATOS_BOOT_VIDEO_FREEZE=0", b"STRATOS_MF_POOL=1", b"envVars=x"):
                with self.assertRaises(ValueError):
                    mf.activate(raw + bad)
            check.return_value = b"/data/other"
            with self.assertRaises(ValueError):
                mf.activate(raw)

    def test_rollback_does_not_require_local_build(self):
        with patch.object(mf, "artifact", side_effect=AssertionError()), \
             patch.object(mf.fex, "private") as send:
            mf.switch(False)
            script, data = send.call_args.args
            self.assertIsNone(data)
            self.assertIn(mf.STOCK, script)
            self.assertIn("pidof wineserver", script)
