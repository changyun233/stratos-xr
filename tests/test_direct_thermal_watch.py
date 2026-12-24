from contextlib import redirect_stdout
import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import direct_thermal_watch as watch
from scripts import pico_boot, record_direct_windows


class ThermalWatchTest(unittest.TestCase):
    boot = {
        "pid": 1,
        "start_ticks": 2,
        "build_id": "5",
        "clock": "CLOCK_BOOTTIME",
        "process_created": {"earliest_ns": 20, "latest_ns": 29},
    }

    def test_threshold_cancels_pending_windows_using_only_read_commands(self):
        identity = pico_boot.Identity(1, 2, 100, "5")
        with TemporaryDirectory() as directory:
            run = Path(directory)
            (run / "boot.json").write_text(json.dumps(self.boot))
            with (
                patch.object(pico_boot, "read_identity", return_value=identity),
                patch.object(pico_boot, "read_clock", side_effect=[
                    pico_boot.Bounds(40, 49), pico_boot.Bounds(50, 59),
                    pico_boot.Bounds(60, 69), pico_boot.Bounds(70, 79),
                ]),
                patch.object(pico_boot, "shell", side_effect=[
                    b"Thermal Status: 1\n", b"Thermal Status: 2\n",
                ]) as shell,
                patch.object(watch.time, "sleep"),
                redirect_stdout(io.StringIO()) as log,
            ):
                self.assertEqual(watch.watch(["adb"], run, 20, stop_status=2), 2)
            self.assertTrue((run / "stop-sched").exists())
            self.assertEqual(shell.call_count, 2)
            for sent in shell.call_args_list:
                self.assertTrue(sent.args[1].startswith("dumpsys thermalservice | sed "))
            self.assertEqual(len(log.getvalue().splitlines()), 2)
            statuses = [json.loads(line) for line in (run / "thermal-watch.jsonl").read_text().splitlines()]
            self.assertEqual([row["status"] for row in statuses], [1, 2])
            self.assertEqual(statuses[-1]["game_age_ns"], {"earliest": 31, "latest": 59})

    def test_default_observes_heat_and_missing_sensor_without_stopping_windows(self):
        with TemporaryDirectory() as directory:
            run = Path(directory)
            (run / "boot.json").write_text(json.dumps(self.boot))
            with (
                patch.object(watch, "sample", side_effect=[
                    {"status": 3}, ValueError, watch.IdentityLost,
                ]),
                patch.object(watch.time, "sleep"),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(watch.watch(["adb"], run, 20), 1)
            self.assertFalse((run / "stop-sched").exists())
            rows = [json.loads(line) for line in (run / "thermal-watch.jsonl").read_text().splitlines()]
            self.assertEqual([row["status"] for row in rows], [3, None, None])
            self.assertEqual(rows[1]["reason"], "thermal_observation_unavailable")

    def test_scheduler_rechecks_stop_before_recording_due_window(self):
        with TemporaryDirectory() as directory:
            repo = Path(directory)
            run = repo / "build" / "trial"
            run.mkdir(parents=True)
            (run / "thermal-watch.jsonl").write_text('{"status":1}\n')
            def observations(path):
                (run / "stop-sched").touch()
                return [(1, 3), (13, 3)]
            with (
                patch.object(record_direct_windows, "REPO", repo),
                patch.object(sys, "argv", ["record_direct_windows", str(run)]),
                patch.dict(record_direct_windows.os.environ, {"ANDROID_SERIAL": "authorized-device"}),
                patch.object(record_direct_windows, "observations", side_effect=observations),
                patch.object(record_direct_windows.subprocess, "run") as capture,
            ):
                record_direct_windows.main()
            capture.assert_not_called()


if __name__ == "__main__":
    unittest.main()
