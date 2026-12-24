import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import record_direct_video_windows as windows


class DirectVideoWindowTest(unittest.TestCase):
    def test_progress_ignores_incomplete_append(self):
        with tempfile.TemporaryDirectory() as temp:
            watch = Path(temp) / "watch"
            watch.write_text("age_s vfs_done\n95 2\n100 3\n108 3\n113 4")
            self.assertEqual(windows.watch_progress(watch), (108, 3, 100))
            watch.write_text(watch.read_text() + "\n")
            self.assertEqual(windows.watch_progress(watch), (113, 4, 100))

    def test_sequence_and_observer_lengths(self):
        progress = [(108, 3, 100), (120, 3, 100), (160, 3, 100), (186, 3, 100)]
        with patch.object(windows, "watch_progress", side_effect=progress), \
                patch.object(windows, "run_observer", return_value=True) as observer, \
                redirect_output():
            self.assertEqual(windows.schedule(Path("build/run"), 350), 0)
        tasks = [call.args[1] for call in observer.call_args_list]
        self.assertEqual(tasks, ["sched-before", "video-frame-interval", "thread-faults-vfs4", "sched-after"])
        video = windows.observer_command(Path("build/run"), tasks[1])
        role = windows.observer_command(Path("build/run"), tasks[2])
        self.assertEqual(video[-2:], ["--seconds", "30"])
        self.assertEqual(role[-2:], ["--seconds", "5"])

    def test_stop_markers_prevent_launch(self):
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp)
            for marker in ("stop-pair", "stop-sched"):
                with self.subTest(marker=marker), \
                        patch.object(windows.subprocess, "run") as launch, redirect_output():
                    flag = run / marker
                    flag.touch()
                    self.assertEqual(windows.schedule(run, 350), 1)
                    self.assertFalse(windows.run_observer(run, "sched-before", 5))
                    launch.assert_not_called()
                    flag.unlink()

    def test_late_window_is_skipped_and_phase_end_prevents_next_launch(self):
        with patch.object(windows, "watch_progress", side_effect=[(120, 3, 100), (120, 3, 100), (170, 4, 100)]), \
                patch.object(windows, "run_observer", return_value=True) as observer, redirect_output():
            self.assertEqual(windows.schedule(Path("build/run"), 350), 1)
        self.assertEqual(observer.call_args.args[1], "video-frame-interval")
        observer.assert_called_once()

    def test_expired_deadline_does_not_launch(self):
        with patch.object(windows.time, "monotonic", side_effect=[0, 1]), \
                patch.object(windows, "run_observer") as observer, redirect_output():
            self.assertEqual(windows.schedule(Path("build/run"), 1), 1)
        observer.assert_not_called()


def redirect_output():
    return contextlib.redirect_stdout(io.StringIO())
