from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts import record_boot_profile as capture


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "boot.pftrace"
        self.id = capture.pico_boot.Identity(88, 200, 100, "27379955")
        self.now = capture.boot_compare.Bounds(3000000000, 3009999999)
        self.after = capture.boot_compare.Bounds(8000000000, 8009999999)
        self.run = capture.pico_boot.boot_record(capture.pico_boot.observe(self.id, self.now), "warm")

    def test_separate_leaders_and_targets(self):
        for arg in (0, True, -1, "9", 2**31):
            with self.assertRaises(ValueError):
                capture.config(arg, False)
        text = capture.config(99, False)
        self.assertEqual(text.count("target_pid: 99 "), 2)
        self.assertNotIn("followers", text)
        self.assertNotIn("linux.ftrace", text)
        self.assertEqual(text.count("counter: HW_"), 2)
        self.assertIn("target_buffer: 1", capture.config(99, True))

    def test_changes_rejected(self):
        with patch.object(capture.pico_boot, "read_identity", return_value=self.id), \
             patch.object(capture.pico_boot, "read_clock", return_value=self.now), \
             patch.object(capture.pico_boot, "shell", return_value=b"0\n"):
            with self.assertRaisesRegex(ValueError, "policy"):
                capture.verify([], self.run)
            for key in ("pid", "start_ticks", "build_id", "clock", "process_created"):
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "mismatch"):
                    capture.verify([], dict(self.run, **{key: None}))

    def test_success_and_no_overwrite(self):
        with patch.object(capture.pico_boot, "read_identity", return_value=self.id), \
             patch.object(capture.pico_boot, "read_clock", side_effect=[self.now, self.after]), \
             patch.object(capture.pico_boot, "shell", return_value=b"1\n"), \
             patch.object(capture.subprocess, "run") as run:
            run.return_value.stdout = b"x" * 8192
            self.assertEqual(capture.record(["adb"], self.run, self.out, True)["bytes"], 8192)
            self.assertTrue(self.out.with_suffix(".capture.json").is_file())
            with self.assertRaises(FileExistsError):
                capture.record(["adb"], self.run, self.out, True)
            run.assert_called_once()

    def test_no_empty_export(self):
        with patch.object(capture.pico_boot, "read_identity", return_value=self.id), \
             patch.object(capture.pico_boot, "read_clock", side_effect=[self.now, self.after]), \
             patch.object(capture.pico_boot, "shell", return_value=b"1"), \
             patch.object(capture.subprocess, "run") as run:
            run.return_value.stdout = b"x" * 730
            with self.assertRaisesRegex(ValueError, "substantial"):
                capture.record(["adb"], self.run, self.out, False)
            self.assertFalse(self.out.exists())
