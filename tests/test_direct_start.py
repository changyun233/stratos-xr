import unittest
from unittest.mock import patch

from scripts import direct_start as start

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None


@unittest.skipIf(cv2 is None, "optional OpenCV missing")
class ScreenTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        for x, y, label in [(1039, 928, "ACCESS"), (1347, 922, "GO")]:
            cv2.rectangle(self.frame, (x - 10, y - 10), (x + 250, y + 80), (165, 70, 20), -1)
            cv2.putText(self.frame, label, (x, y + 17), cv2.FONT_HERSHEY_SIMPLEX,
                        0.5, (255, 255, 255), 2)
        self.templates = start.labels(self.frame)

    def test_shifted_pair(self):
        self.assertTrue(start.matches(np.roll(self.frame, -70, axis=0), self.templates))

    def test_incomplete_or_wrong_color(self):
        self.frame[950:, 1347:] = 255
        self.assertFalse(start.matches(self.frame, self.templates))
        self.frame[:, :1300] = 0
        self.assertFalse(start.matches(self.frame, self.templates))
        with self.assertRaises(ValueError):
            start.labels(self.frame)

    def test_highlight_requires_inverted_raised_start(self):
        self.assertFalse(start.matches(self.frame, self.templates, highlighted=True))
        self.frame[912:1002, 1337:1597] = 255
        self.frame[922:945, 1347:1382] = 255 - self.templates[1][:, :, None]
        self.assertFalse(start.matches(self.frame, self.templates, highlighted=True))
        patch = 255 - self.templates[1]
        self.frame[876:966, 1337:1597] = 255
        self.frame[886:909, 1347:1382] = patch[:, :, None]
        self.assertTrue(start.matches(self.frame, self.templates, highlighted=True))
        self.assertFalse(start.matches(self.frame, self.templates))

    def test_wrong_spacing(self):
        self.frame[:, 1300:] = np.roll(self.frame[:, 1300:], 65, axis=1)
        self.assertFalse(start.matches(self.frame, self.templates))


class InputTests(unittest.TestCase):
    def setUp(self):
        self.record = dict(schema_version=1, clock="CLOCK_BOOTTIME", pid=123,
                           start_ticks=42, build_id="27379955")
        self.identity = start.pico_boot.Identity(123, 42, 100, "27379955")
        self.clock = self.mock(start.pico_boot, "read_clock")
        self.clock.side_effect = [start.pico_boot.Bounds(n, n + 1) for n in range(10, 100, 2)]
        self.read = self.mock(start.pico_boot, "read_identity")
        self.read.return_value = self.identity
        self.capture = self.mock(start, "capture")
        self.send = self.mock(start.subprocess, "run")
        self.mock(start.time, "sleep")

    def mock(self, obj, name):
        p = patch.object(obj, name)
        self.addCleanup(p.stop)
        return p.start()

    def test_only_consecutive_and_once(self):
        self.capture.side_effect = [True, False, True, True, True]
        result = start.observe(self.record, "serial", (), 5, True)
        self.assertEqual(self.capture.call_count, 4)
        self.assertEqual(self.send.call_count, 1)
        self.assertEqual(self.send.call_args.args[0][-2:], ["press-start", "serial"])
        self.assertEqual(result["milestones"]["start_clicked"], {"earliest_ns": 26, "latest_ns": 29})

    def test_no_match(self):
        self.capture.side_effect = [True, False, True]
        with self.assertRaises(ValueError):
            start.observe(self.record, "serial", (), 3, True)
        self.send.assert_not_called()

    def test_dry_run(self):
        self.capture.return_value = True
        marks = start.observe(self.record, "serial", (), 2, False)
        self.assertEqual(list(marks["milestones"]), ["start_confirmed"])
        self.send.assert_not_called()

    def test_capture_failure_is_distinct_from_ambiguous_press(self):
        self.capture.side_effect = start.subprocess.CalledProcessError(3, ["pico-cli"])
        with self.assertRaisesRegex(ValueError, "screenshot failed before sending input"):
            start.observe(self.record, "serial", (), 2, True)
        self.send.assert_not_called()

    def test_display_capture_still_requires_consecutive_matches(self):
        self.capture.side_effect = [False, True, True]
        marks = start.observe(self.record, "serial", (), 3, False, display_capture=True)
        self.assertEqual(list(marks["milestones"]), ["start_confirmed"])
        self.capture.assert_called_with("serial", (), False, True)
        self.send.assert_not_called()

    def test_relaunch(self):
        self.read.side_effect = [self.identity, self.identity, start.pico_boot.Identity(123, 43, 100, "27379955")]
        self.capture.return_value = True
        with self.assertRaises(ValueError):
            start.observe(self.record, "serial", (), 2, True)
        self.send.assert_not_called()
