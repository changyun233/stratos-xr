import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from run_foc_host import HostTransport, PROBE


class HostTransportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.transport = HostTransport(
            self.root / "wine", self.root / "prefix", self.root / "runtime", 2,
        )
        self.cache = self.transport.foc_dir / "data/cache"
        self.cache.mkdir(parents=True)

    def test_put_probe_replaces_file_without_writing_through_existing_link(self):
        previous = self.root / "previous"
        previous.write_bytes(b"original")
        probe = self.transport.foc_dir / "focprobe.exe"
        probe.symlink_to(previous)

        self.transport.put_probe(b"changed")
        self.assertFalse(probe.is_symlink())
        self.assertEqual(probe.read_bytes(), b"changed")
        self.assertEqual(previous.read_bytes(), b"original")
        self.assertEqual(list(self.transport.foc_dir.glob(".probe-*")), [])

    def test_cache_requires_a_matching_name_and_regular_unlinked_file(self):
        filename = "focprobe.exe-0000000000000000-1111111111111111"
        cache_file = self.cache / filename
        cache_file.write_bytes(b"FXCC")
        self.assertEqual(self.transport.read_cache(filename), b"FXCC")
        for name in ("../" + filename, filename + ".tmp", "another.exe-0000000000000000-1111111111111111"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "invalid FOC cache filename"):
                self.transport.read_cache(name)

        cache_file.unlink()
        cache_file.symlink_to(self.root / "outside")
        with self.assertRaisesRegex(ValueError, "could not read FOC cache"):
            self.transport.read_cache(filename)
        cache_file.unlink()
        os.mkfifo(cache_file)
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.transport.read_cache(filename)

    @patch("run_foc_host.subprocess.run")
    def test_run_preserves_combined_output_and_exit_status(self, run):
        run.return_value = subprocess.CompletedProcess([], 17, b"line 1\r\nline 2\n")
        status, output = self.transport.run([PROBE, "--test"], {"FEX_DISKCACHE": "1"})
        self.assertEqual((status, output), (17, b"line 1\r\nline 2\n"))
        self.assertEqual(run.call_args.args[0], [self.transport.loader, PROBE, "--test"])
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.STDOUT)
        self.assertEqual(run.call_args.kwargs["env"]["FEX_DISKCACHE"], "1")
        self.assertEqual(run.call_args.kwargs["env"]["PROTON_NO_NTSYNC"], "1")

    @patch("run_foc_host.subprocess.run")
    def test_run_converts_timeout_and_rejects_runtime_overrides(self, run):
        run.side_effect = subprocess.TimeoutExpired("wine", 2)
        with self.assertRaisesRegex(ValueError, "could not complete"):
            self.transport.run([PROBE], {})
        with self.assertRaisesRegex(ValueError, "override"):
            self.transport.run([PROBE], {"WINEPREFIX": "/"})
        with self.assertRaisesRegex(ValueError, "unexpected FOC executable"):
            self.transport.run([r"C:\other.exe"], {})
        run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
