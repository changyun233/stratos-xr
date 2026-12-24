import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import window_mf_pool as pool, window_1080 as window


class PoolTest(unittest.TestCase):
    def test_activation_checks_private_pair_and_single_env(self):
        raw = b"stratosWindow=1\nmapMergeShim=1\nenvVars=KEY=V\n"
        path = b"/data/user/0/com.winlator.cmod/" + pool.PAIR.encode()
        with patch.object(pool.fex, "private", return_value=path) as check:
            self.assertEqual(pool.activate(raw), raw[:-1] + b" STRATOS_MF_POOL=1 WINEDLLPATH=" + path + b"\n")
            for digest in (pool.UNIX, pool.EXPECTED, pool.STOCK):
                self.assertIn(digest, check.call_args.args[0])
            for bad in (b"WINEDLLPATH=x", b"STRATOS_MF_POOL=0", b"envVars=x"):
                with self.assertRaises(ValueError):
                    pool.activate(raw + bad)
            self.assertEqual(check.call_count, 1)
            check.return_value = b"/data/other"
            with self.assertRaises(ValueError):
                pool.activate(raw)

    def test_rollback_does_not_require_local_build(self):
        with patch.object(pool, "artifact", side_effect=AssertionError()), patch.object(pool.fex, "private") as send:
            pool.switch(False)
            script, data = send.call_args.args
            self.assertIsNone(data)
            self.assertIn('cat "$b" > "$tmp"', script)
            self.assertIn(pool.STOCK, script)
            self.assertIn("pidof wineserver", script)

    def test_explicit_candidate_path_still_requires_pinned_pe(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "candidate.dll"
            path.write_bytes(b"MZ" + b"\0" * 62 + b"Wine builtin DLL\0"
                             + (pool.FLAG.decode() + "\0").encode("utf-16-le")
                             + (pool.MODULE.encode() + b".dll\0") * 2
                             + b"stratos-mf-pool v=1 ")
            with patch.dict(os.environ, {"STRATOS_MF_POOL_ARTIFACT": str(path)}):
                with self.assertRaises(ValueError):
                    pool.artifact()
                with patch.object(pool, "EXPECTED", pool.fex.sha(path.read_bytes())):
                    self.assertEqual(pool.artifact(), path.read_bytes())

    def test_requires_hardware_color_path(self):
        with self.assertRaises(ValueError):
            window.launch(mf_pool=True)
