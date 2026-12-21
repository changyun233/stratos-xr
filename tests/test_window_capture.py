from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import window_capture as capture
from scripts import window_fps as fps
from tests.test_window_codec_evidence import codec_snapshot


SECOND = fps.NANOSECONDS
NAME = "window-present-108-1-25000.csv"
ANDROID_PID = 1234
TOKEN = "1122:33:44"


class WindowCaptureTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.time = 0
        self.first = 20 * SECOND
        self.cursor = 22 * SECOND
        self.start = self.cursor + 4 * SECOND
        self.end = self.start + fps.MIN_DURATION_NS
        self.scene = "c172-runway"
        self.folder = self.root / "build/benchmarks" / f"{self.scene}-{self.start}"

        mocks = ExitStack()
        self.addCleanup(mocks.close)
        self.read = mocks.enter_context(patch.object(capture, "read_point"))
        self.identify = mocks.enter_context(patch.object(capture, "identify", return_value=TOKEN))
        self.export = mocks.enter_context(patch.object(capture, "export_trace", return_value=self.trace(self.end)))
        self.graphics = mocks.enter_context(patch.object(capture, "config_digest", return_value="a" * 64))
        before = codec_snapshot(ANDROID_PID, ticks=1122)
        after = codec_snapshot(ANDROID_PID, ticks=1122, frames=15, log_size=950)
        self.codec = mocks.enter_context(patch.object(capture, "collect_codec_evidence", side_effect=[before, after]))
        self.compare = mocks.enter_context(patch.object(capture, "compare_codec_evidence", wraps=capture.compare_codec_evidence))
        mocks.enter_context(patch.object(capture, "ROOT", self.root))
        mocks.enter_context(patch.object(capture.time, "monotonic", lambda: self.time))
        mocks.enter_context(patch.object(capture.time, "sleep", self.advance))
        mocks.enter_context(redirect_stdout(StringIO()))

    def advance(self, seconds):
        self.time += seconds

    def trace(self, last):
        samples = [fps.VKD3D_HEADER]
        for seq, time in enumerate(range(self.start - SECOND, last + 1, SECOND // 40)):
            samples.append(f"{seq},{time},1920,1080,1920,1080")
        return ("\n".join(samples) + "\n").encode("ascii")

    def run_capture(self):
        return capture.capture(ANDROID_PID, NAME, self.scene)

    def assert_no_report(self):
        self.assertFalse((self.folder / "result.json").exists())

    def test_conversion_review_checks_specific_plugin_at_both_boundaries(self):
        self.check_diagnostic(trace=True, meta=False)

    def test_converter_meta_checks_specific_plugin_at_both_boundaries(self):
        self.check_diagnostic(trace=False, meta=True)

    def check_diagnostic(self, *, trace, meta):
        self.read.side_effect = [self.first, self.cursor, self.end]
        self.export.return_value = self.trace(self.end + SECOND)
        with patch("scripts.window_hwvideo.hardware_plugin", return_value=b"diagnostic plugin") as plugin:
            self.assertEqual(capture.capture(ANDROID_PID, NAME, self.scene,
                                             conversion_trace=trace, conversion_meta=meta), 0)
            plugin.assert_called_once_with(trace, conversion_meta=meta)
        self.assertEqual(len(self.codec.call_args_list), 2)
        for checked in self.codec.call_args_list:
            self.assertEqual(checked.kwargs["expected_plugin_sha256"], capture.sha(b"diagnostic plugin"))

    def test_capture_marks_forward_only_boundaries_and_binds_trace_hash(self):
        self.read.side_effect = [self.first, self.cursor, self.end - 1, self.end]
        self.export.return_value = self.trace(self.end + SECOND)
        self.assertEqual(self.run_capture(), 0)
        metadata = json.loads((self.folder / "scene.json").read_text(encoding="utf-8"))
        report = json.loads((self.folder / "result.json").read_text(encoding="utf-8"))
        self.assertEqual((metadata["start_ns"], metadata["end_ns"]), (self.start, self.end))
        self.assertEqual(metadata["timestamp_file_sha256"], capture.sha(self.export.return_value))
        self.assertEqual(metadata["aircraft"], "Cessna 172")
        self.assertEqual(metadata["pid"], ANDROID_PID)
        self.assertTrue(metadata["hardware_video"]["start"]["verified"])
        self.assertTrue(metadata["hardware_video"]["end"]["verified"])
        self.assertEqual(metadata["hardware_video"]["end"]["hardware_frames_reported"], 15)
        self.assertEqual(report["first_present_ns"], self.start)
        self.assertEqual(report["last_present_ns"], self.end)
        self.assertEqual(report["metrics"]["slowest_25_percent_fps"], 40)
        for sample in self.read.call_args_list:
            self.assertEqual(sample.args, (ANDROID_PID, NAME, TOKEN))
        self.export.assert_called_once_with(ANDROID_PID, NAME, TOKEN)

    def test_require_hardware_output_from_same_process(self):
        self.codec.side_effect = [{"verified": False, "acceptance_issues": ["missing output"]},
                                  codec_snapshot(ANDROID_PID, ticks=2222)]
        with self.assertRaisesRegex(ValueError, "missing output"):
            self.run_capture()
        with self.assertRaisesRegex(ValueError, "another process"):
            self.run_capture()
        self.read.assert_not_called()

    def test_reject_changed_registry(self):
        self.read.side_effect = [self.first, self.cursor, self.end]
        self.compare.return_value = ["registry was replaced"]
        with self.assertRaisesRegex(ValueError, "registry was replaced"):
            self.run_capture()
        self.assert_no_report()

    def test_ignore_stale_same_name_before_starting_measurement(self):
        self.read.side_effect = [self.first, self.first]
        with self.assertRaisesRegex(ValueError, "not live"):
            self.run_capture()
        self.export.assert_not_called()
        self.assertFalse(self.folder.exists())

    def test_reject_restarted_process_during_poll(self):
        failed_guard = subprocess.CalledProcessError(1, "device identity guard")
        self.read.side_effect = [self.first, self.cursor, failed_guard]
        with self.assertRaises((ValueError, subprocess.CalledProcessError)):
            self.run_capture()
        self.export.assert_not_called()
        self.assert_no_report()

    def test_reject_identity_change_at_end_despite_complete_trace(self):
        self.read.side_effect = [self.first, self.cursor, self.end]
        self.identify.side_effect = [TOKEN, "restarted-process-or-replaced-trace"]
        with self.assertRaises(ValueError):
            self.run_capture()
        self.assert_no_report()

    def test_reject_timestamp_regression(self):
        self.read.side_effect = [self.first, self.cursor, self.cursor - 1, self.end]
        with self.assertRaises(ValueError):
            self.run_capture()
        self.export.assert_not_called()
        self.assert_no_report()

    def test_time_out_while_live_trace_stops_before_end(self):
        self.read.side_effect = [self.first, self.cursor] + [self.cursor + SECOND] * 100
        with self.assertRaisesRegex(ValueError, "did not cover the scene"):
            self.run_capture()
        self.assertGreaterEqual(self.time, 240)
        self.export.assert_not_called()
        self.assert_no_report()

    def test_reject_final_poll_that_returns_after_timeout(self):
        points = iter([self.first, self.cursor, self.end])

        def late_point(*_):
            point = next(points)
            if point == self.end:
                self.advance(240)
            return point

        self.read.side_effect = late_point
        with self.assertRaisesRegex(ValueError, "did not cover the scene"):
            self.run_capture()
        self.export.assert_not_called()
        self.assert_no_report()

    def test_reject_export_without_the_final_boundary(self):
        self.read.side_effect = [self.first, self.cursor, self.end]
        self.export.return_value = self.trace(self.end - 1)
        with self.assertRaisesRegex(ValueError, "cover both scene boundaries"):
            self.run_capture()
        self.assert_no_report()

    def test_reject_changed_graphics(self):
        self.read.side_effect = [self.first, self.cursor, self.end]
        self.graphics.side_effect = ["first-graphics-digest", "changed-graphics-digest"]
        with self.assertRaisesRegex(ValueError, "graphics options changed"):
            self.run_capture()
        self.assert_no_report()


class WindowCaptureDeviceGuardTest(unittest.TestCase):
    report = (b"desktop=shell\n"
              b"messagePump=responded elapsedMs=1 error=0 minimized=0\n"
              b"class=AceApp size=1920x1080 enabled=1 foreground=1\n"
              b"gamePid=108 visible=1 dialogs=0\n")

    def test_identify_matches_wine_pid_and_foreground_window(self):
        with patch.object(capture, "device", return_value=b"12:34:56\n") as device, \
                patch.object(capture.subprocess, "check_output", return_value=self.report) as probe:
            self.assertEqual(capture.identify(ANDROID_PID, NAME), "12:34:56")
            self.assertIn(f"/proc/{ANDROID_PID}/stat", device.call_args.args[0])
            self.assertEqual(probe.call_args.args[0][-1], "window")
            for report in (self.report.replace(b"gamePid=108", b"gamePid=109"),
                           self.report.replace(b"foreground=1", b"foreground=0"),
                           self.report.replace(b"1920x1080", b"1280x720"),
                           self.report.replace(b"dialogs=0", b"dialogs=1")):
                with self.subTest(report=report), self.assertRaises(ValueError):
                    probe.return_value = report
                    capture.identify(ANDROID_PID, NAME)

    def test_sample_and_export_use_same_verified_file_descriptor(self):
        raw = b"15,550000,1920,1080,1920,1080\n"
        with patch.object(capture, "device", return_value=raw) as device:
            self.assertEqual(capture.read_point(ANDROID_PID, NAME, "12:34:56"), 550000)
            self.assertEqual(capture.export_trace(ANDROID_PID, NAME, "12:34:56"), raw)
            for request, operation in zip(device.call_args_list, ("tail -n 1 <&3", "cat <&3")):
                command, = request.args
                self.assertIn(f"exec 3< {NAME}", command)
                self.assertIn("stat -Lc '%d:%i' /proc/$$/fd/3", command)
                self.assertIn('test "$identity" = "12:34:56"', command)
                self.assertTrue(command.endswith(operation))

    def test_reject_path_and_token_injection_before_device_access(self):
        with patch.object(capture, "device") as device:
            for name, token in (("../" + NAME, "12:34:56"), (NAME, "12:34:56;pwd")):
                with self.subTest(name=name, token=token), self.assertRaises(ValueError):
                    capture.read_point(ANDROID_PID, name, token)
            device.assert_not_called()


if __name__ == "__main__":
    unittest.main()
