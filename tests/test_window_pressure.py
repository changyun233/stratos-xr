from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import boot_compare, window_pressure as pressure


HEADER = "uptime_s scan_direct refault_file majfault gfx_total_kib available_kib\n"
SAMPLES = HEADER + (
    "15.00 10 100 20 200 1050\n"
    "16.02 12 103 23 210 1000\n"
    "17.44 22 110 24 263 860\n"
    "18.49 25 112 30 239 800\n"
)


class WindowPressureTest(unittest.TestCase):
    def summarize(self, text=SAMPLES, start=None, end=None, created=None, basis="uptime"):
        samples, _ = pressure.read_pressure(text)
        return pressure.summarize_pressure(samples, created, basis, start, end, 2_500_000_000)

    def test_conservative_bounded_counter_deltas_and_gauge_extrema(self):
        report = self.summarize(start=16 * pressure.SECOND, end=18_500_000_000)
        self.assertEqual(report["selected_samples"], 3)
        counter = report["metrics"]["scan_direct"]
        self.assertEqual(counter["observed_delta"], 13)
        self.assertEqual(counter["valid_span_s"], 2.47)
        self.assertEqual(counter["peak_rate"]["start"], {"uptime_s": 16.02, "value": 12})
        self.assertEqual(counter["peak_rate"]["end"], {"uptime_s": 17.44, "value": 22})
        self.assertAlmostEqual(counter["peak_rate"]["per_second"], 10 / 1.42)
        self.assertEqual(report["metrics"]["refault_file"]["observed_delta"], 9)
        self.assertEqual(report["metrics"]["majfault"]["observed_delta"], 7)
        gfx = report["metrics"]["gfx_total_kib"]
        self.assertEqual(gfx["max"], {"uptime_s": 17.44, "value": 263})
        self.assertEqual(gfx["fastest_rise"]["delta"], 53)
        self.assertEqual(gfx["fastest_drop"]["delta"], -24)
        available = report["metrics"]["available_kib"]
        self.assertEqual(available["min"], {"uptime_s": 18.49, "value": 800})
        self.assertEqual(available["fastest_drop"]["delta"], -140)
        self.assertIsNone(available["fastest_rise"])

    def test_missing_reset_and_gap_never_contribute_counter_deltas(self):
        report = self.summarize("uptime_s scan_direct available_kib\n"
                                "1.00 10 30\n2.00 20 20\n3.00 3 12\n"
                                "4.00 - -\n5.00 9 16\n8.00 90 12\n9.00 95 5\n")
        counter = report["metrics"]["scan_direct"]
        self.assertEqual(counter["observed_delta"], 15)
        self.assertEqual(counter["valid_intervals"], 2)
        self.assertEqual(counter["valid_span_s"], 2.0)
        self.assertEqual(counter["skipped_intervals"], {"gap": 1, "missing": 2, "reset": 1})
        self.assertEqual(report["gaps"], [{"start": {"uptime_s": 5.0}, "end": {"uptime_s": 8.0},
                                           "sample_span_s": 3.0}])
        self.assertIsNone(report["metrics"]["refault_file"]["observed_delta"])
        self.assertIsNone(report["metrics"]["gfx_total_kib"]["max"])
        self.assertEqual(report["metrics"]["available_kib"]["fastest_drop"]["delta"], -10)

    def test_uptime_and_creation_bounds_control_age_selection(self):
        created = boot_compare.Bounds(15_000_000_000, 15_009_999_999)
        report = self.summarize(created=created, basis="age", start=0, end=2_500_000_000)
        self.assertEqual(report["selected_samples"], 2)
        self.assertEqual(report["log_first"]["age_s"], [-0.009999999, 0.009999999])
        self.assertEqual(report["first"]["age_s"], [1.010000001, 1.029999999])
        self.assertEqual(report["last"]["age_s"], [2.430000001, 2.449999999])
        self.assertEqual(report["metrics"]["scan_direct"]["observed_delta"], 10)
        # A centisecond clock reading has an uncertainty interval.
        narrow = self.summarize(start=16_020_000_000, end=17_440_000_000)
        self.assertEqual(narrow["selected_samples"], 1)
        self.assertIsNone(narrow["metrics"]["scan_direct"]["observed_delta"])
        empty = self.summarize(start=99_000_000_000)
        self.assertIsNone(empty["first"])
        self.assertIsNone(empty["span_s"])

    def test_rejects_invalid_or_nonmonotonic_data_and_ignores_partial_write(self):
        for extra in ("18.49 1 2 3 4 5\n", "14.49 1 2 3 4 5\n", "19.4 1 2 3 4 5\n",
                      "19.40 1 -1 3 4 5\n", "19.40 1 2\n"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                pressure.read_pressure(SAMPLES + extra)
        points, dropped = pressure.read_pressure(SAMPLES + "19.40 1 2")
        self.assertEqual(len(points), 4)
        self.assertTrue(dropped)
        with self.assertRaisesRegex(ValueError, "greater than"):
            self.summarize(start=10, end=10)

    def test_cli_aligns_watch_to_same_run_using_boot_evidence(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            trace, boot, watch = [root / name for name in ("pressure", "boot", "watch")]
            trace.write_text(SAMPLES)
            boot.write_text(json.dumps({"schema_version": 1, "platform": "pico", "clock": "CLOCK_BOOTTIME",
                                        "pid": 17, "process_created": {"earliest_ns": 12_000_000_000,
                                                                       "latest_ns": 12_009_999_999}}))
            watch.write_text("time age_s avail_MiB game_anon_MiB\n"
                             "23:59:58 2 1000 -\n00:00:00 4 900 90\n00:00:03 7 700 100\n")
            output = StringIO()
            with redirect_stdout(output):
                status = pressure.main([str(trace), "--boot-record", str(boot), "--watch", str(watch)])
            self.assertEqual(status, 0)
            report = json.loads(output.getvalue())
            self.assertEqual(report["basis"], "age")
            watch_start = report["watch"]["pressure_log_start"]
            self.assertEqual(watch_start["at_or_before"]["time"], "23:59:58")
            self.assertEqual(watch_start["at_or_after"]["time"], "00:00:00")
            self.assertIsNone(watch_start["at_or_before"]["game_anon_MiB"])
            self.assertEqual(report["watch"]["selected_end"]["at_or_after"]["age_s"], 7)
            boot.write_text(boot.read_text().replace("CLOCK_BOOTTIME", "CLOCK_MONOTONIC"))
            with redirect_stderr(StringIO()) as error:
                status = pressure.main([str(trace), "--boot-record", str(boot)])
            self.assertEqual(status, 2)
            self.assertIn("CLOCK_BOOTTIME", error.getvalue())


if __name__ == "__main__":
    unittest.main()
