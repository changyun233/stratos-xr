from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import boot_compare as boot, window_landmarks as landmarks, window_pressure as pressure


S = pressure.SECOND
MS = S // 1000
MIB = 1024
CREATED = boot.Bounds(90 * S, 90 * S + 5 * MS)
FIELDS = ("uptime_s", *pressure.GAUGES, *landmarks.COUNTERS)


def capture(*, until=174, omit=(), changes=None):
    modifications = changes or {}
    lines = [" ".join(FIELDS)]
    for stamp in range(100, until + 1):
        if stamp in omit:
            continue
        gfx = 2850 if stamp >= 140 else 2430 if stamp >= 120 or stamp in (110, 111) else 1800
        row = dict(uptime_s=f"{stamp}.00", available_kib=(4000 - stamp) * MIB, gfx_total_kib=gfx * MIB,
                   swapfree_kib=(16000 - stamp * 2) * MIB, swapin=123 * stamp, swapout=234 * stamp,
                   majfault=19 * stamp, scan_direct=2 * stamp)
        row.update(modifications.get(stamp, {}))
        lines.append(" ".join(str(row[k]) for k in FIELDS))
    return "\n".join(lines) + "\n"


def evaluate(data=None, vfs=100 * S, **options):
    samples, dropped = pressure.read_pressure(data or capture())
    return landmarks.analyze(samples, CREATED, vfs, dropped_tail=dropped, **options)


class WindowLandmarksTest(unittest.TestCase):
    def test_first_three_samples_skip_short_spike_and_use_only_enclosed_deltas(self):
        data = capture(changes={150: {"available_kib": 3, "swapout": 0}})
        report = evaluate(data, vfs=100 * S + 50 * MS)
        first, second = (report["landmarks_mib"][str(key)] for key in (2400, 2800))
        self.assertEqual(first["first_sample"]["boottime_ns"], [120 * S, 120 * S + 10 * MS - 1])
        self.assertEqual(first["first_sample"]["process_age_ns"], [30 * S - 5 * MS, 30 * S + 10 * MS - 1])
        self.assertEqual(first["confirmation_sample"]["boottime_ns"][0], 122 * S)
        self.assertEqual(first["previous_consecutive_below_threshold_boottime_ns"][0], 119 * S)
        self.assertEqual(second["first_sample"]["boottime_ns"][0], 140 * S)

        before = first["before_15s"]
        self.assertEqual(before["coverage"], "complete")
        self.assertEqual(before["left_bracket_boottime_ns"][0], 104 * S)
        self.assertEqual(before["first_in_window_boottime_ns"][0], 106 * S)
        self.assertEqual(before["metrics"]["system_counters"]["swapin"]["delta"], 123 * 14)
        self.assertEqual(before["metrics"]["system_counters"]["swapin"]["per_second"], 123)

        after = first["after_30s"]
        self.assertEqual(after["coverage"], "complete")
        self.assertEqual(after["right_bracket_boottime_ns"][0], 151 * S)
        self.assertEqual(after["last_in_window_boottime_ns"][0], 149 * S)
        self.assertEqual(after["metrics"]["sampled_gauges_kib"]["available_kib"]["min"]["value"], 3851 * MIB)
        self.assertEqual(after["metrics"]["sampled_gauges_kib"]["swapfree_kib"]["min"]["value"], 15702 * MIB)
        self.assertEqual(after["metrics"]["system_counters"]["swapout"]["printed_elapsed_ns"], 29 * S)
        self.assertEqual(after["metrics"]["system_counters"]["swapout"]["per_second"], 234)

    def test_gap_prevents_complete_window_and_restarts_confirmation(self):
        interrupted = evaluate(capture(omit=(121, 122, 132, 133, 134)))
        first = interrupted["landmarks_mib"]["2400"]
        self.assertEqual(first["first_sample"]["boottime_ns"][0], 123 * S)
        self.assertIsNone(first["previous_consecutive_below_threshold_boottime_ns"])
        self.assertEqual(first["confirmation_sample"]["boottime_ns"][0], 125 * S)
        self.assertEqual(len(interrupted["sampling_gaps"]), 2)
        self.assertEqual(first["after_30s"]["incomplete_reasons"], ["sampling_gap"])
        self.assertEqual(first["after_30s"]["gaps"][0]["printed_spacing_ns"], 4 * S)
        self.assertIsNone(first["after_30s"]["metrics"])

    def test_missing_gfx_breaks_streak_and_censored_tail_is_unconfirmed(self):
        report = evaluate(capture(changes={121: {"gfx_total_kib": "-"}}), end_ns=142 * S)
        self.assertEqual(report["selected_samples_missing_gfx_total"], 1)
        self.assertEqual(report["landmarks_mib"]["2400"]["first_sample"]["boottime_ns"][0], 122 * S)
        self.assertEqual(report["landmarks_mib"]["2800"], {
            "observation": "not_observed", "unconfirmed_qualifying_tail_samples": 2,
        })

    def test_left_and_right_censoring_respect_vfs_candidate_and_menu_cuts(self):
        report = evaluate(vfs=117 * S, menu_start_ns=150 * S)
        first = report["landmarks_mib"]["2400"]
        self.assertEqual(report["target_end_source"], "earliest_menu_ready")
        self.assertIn("left_censored", first["before_15s"]["incomplete_reasons"])
        self.assertIn("right_censored", first["after_30s"]["incomplete_reasons"])
        self.assertIsNone(first["before_15s"]["metrics"])
        self.assertIsNone(first["after_30s"]["metrics"])

        after = evaluate(end_ns=152 * S, menu_start_ns=155 * S)
        self.assertEqual(after["target_end_source"], "supplied_end")
        self.assertEqual(after["landmarks_mib"]["2400"]["after_30s"]["coverage"], "complete")

    def test_counter_reset_and_missing_gauge_withhold_only_affected_metrics(self):
        report = evaluate(capture(changes={130: {"available_kib": "-", "swapout": 0, "swapin": "-"}}))
        after = report["landmarks_mib"]["2400"]["after_30s"]
        self.assertEqual(after["coverage"], "complete")
        stats = after["metrics"]
        self.assertIsNone(stats["sampled_gauges_kib"]["available_kib"]["min"])
        self.assertEqual(stats["sampled_gauges_kib"]["available_kib"]["missing_samples"], 1)
        self.assertIsNotNone(stats["sampled_gauges_kib"]["swapfree_kib"]["min"])
        self.assertEqual(stats["system_counters"]["swapin"]["skipped_intervals"]["missing"], 2)
        self.assertEqual(stats["system_counters"]["swapout"]["skipped_intervals"]["reset"], 1)
        self.assertIsNone(stats["system_counters"]["swapout"]["per_second"])
        self.assertEqual(stats["system_counters"]["majfault"]["per_second"], 19)

    def test_empty_eligible_scope_has_no_landmark_and_partial_row_is_flagged(self):
        data = evaluate(capture(until=174) + "175.00 1", vfs=176 * S)
        self.assertEqual(data["target_end_source"], "capture_end")
        self.assertEqual(data["selected_samples"], 0)
        self.assertTrue(data["dropped_unterminated_pressure_row"])
        self.assertEqual(data["landmarks_mib"]["2400"]["observation"], "not_observed")

    def test_cli_uses_boot_clock_metadata_and_refuses_inconsistent_bounds(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            trace, record = root / "pressure.log", root / "boot.json"
            trace.write_text(capture())
            run = {"schema_version": 1, "platform": "pico", "clock": "CLOCK_BOOTTIME", "pid": 15,
                   "process_created": {"earliest_ns": 90 * S, "latest_ns": 90 * S + 5 * MS}}
            record.write_text(json.dumps(run))
            args = [str(trace), "--boot-record", str(record), "--vfs4-min-boottime"]
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(landmarks.main(args + ["110.00"]), 0)
            parsed = json.loads(output.getvalue())
            self.assertEqual(parsed["clock"], "CLOCK_BOOTTIME")
            self.assertNotIn('"pid"', output.getvalue())
            for invalid in (args + ["89.0"], args + ["110.0", "--end-boottime", "109.99"]):
                with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    landmarks.main(invalid)

            record.write_text(json.dumps(run | {"clock": "CLOCK_MONOTONIC"}))
            with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit):
                landmarks.main(args + ["110"])
            self.assertIn("CLOCK_BOOTTIME", err.getvalue())


if __name__ == "__main__":
    unittest.main()
