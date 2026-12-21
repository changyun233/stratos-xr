from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

from scripts.window_startup import summarize


HEADER = ("time age_s avail_MiB swap_free_MiB game_anon_MiB game_swap_MiB "
          "steam_anon_MiB steam_swap_MiB cpu_ms runnable_ms vfs_done vfs_last_s "
          "report_age_s frame cpuset cpus\n")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts/window_startup.py"


class WindowStartupTest(unittest.TestCase):
    def test_phases_and_sampled_memory(self):
        report = summarize(HEADER + """
23:59:58 3 3000 8000 1000 0 1000 100 2000 10 - - - - /test 0-3
00:00:03 8 1800 7000 1500 0 2100 0 6000 30 0 - - - /test 0-3
00:00:09 14 400 6000 1200 700 1000 700 10000 130 2 0.0049 - - /test 0-3
00:00:14 19 700 5200 900 800 1500 1000 14100 230 2 0.0049 - - /test 0-3
00:00:25 30 1000 4500 1700 0 1100 300 18500 1030 3 8.8047 -1 5 /test 0-3
00:00:30 35 1150 4650 900 100 2300 0 19100 1110 3 8.8047 0 100 /test 0-3
""")
        self.assertEqual(report["observed_window"], {
            "start_age_s": 3, "end_age_s": 35, "wall_s": 32,
            "cpu_delta_ms": 17100, "runnable_delta_ms": 1100,
        })
        self.assertEqual([(row["vfs_done"], row["first_observed_age_s"],
                           row["prior_observed_age_s"], row["vfs_last_s"])
                          for row in report["vfs_observations"]],
                         [(0, 8, None, None), (2, 14, 8, 0.0049), (3, 30, 19, 8.8047)])
        self.assertEqual([(row["wall_s"], row["cpu_delta_ms"], row["runnable_delta_ms"])
                          for row in report["phases"]],
                         [(5, 4000, 20), (6, 4000, 100), (16, 8500, 900), (5, 600, 80)])
        self.assertEqual(report["memory"], {
            "min_available": {"value_MiB": 400, "age_s": 14},
            "min_swap_free": {"value_MiB": 4500, "age_s": 30},
            "peak_game_anon_plus_swap": {"value_MiB": 1900, "age_s": 14},
            "peak_steam_anon_plus_swap": {"value_MiB": 2500, "age_s": 19},
        })
        coverage = report["coverage"]
        self.assertEqual(coverage["unobserved_vfs_groups"], 1)
        self.assertEqual(coverage["max_sample_gap_s"], 11)
        self.assertEqual(coverage["sample_gaps"], [
            {"start_age_s": 19, "end_age_s": 30, "wall_s": 11},
        ])
        self.assertEqual(coverage["missing_samples_by_field"]["vfs_done"], 1)
        self.assertEqual(coverage["missing_samples_by_field"]["vfs_last_s"], 0)

    def test_duplicates_missing_and_partial_tail(self):
        first = "07:01:01 1 - 6000 400 - - - - 10 - - - - /test 0-3\n"
        second = "07:01:06 6 1000 - - 300 - - 100 40 2 - - - /test 0-3\n"
        duplicate = first.replace("/test", "/elsewhere").replace("07:01:01", "07:01:02")
        report = summarize(HEADER + first + second + HEADER + duplicate + "07:01:11 11",
                           max_gap_s=3)
        coverage = report["coverage"]
        self.assertEqual(report["samples"], 2)
        self.assertEqual(coverage["duplicate_rows"], 1)
        self.assertEqual(coverage["dropped_unterminated_rows"], 1)
        self.assertEqual(coverage["missing_samples_by_field"]["cpu_ms"], 1)
        self.assertEqual(coverage["missing_samples_by_field"]["vfs_last_s"], 1)
        self.assertEqual(coverage["sample_gaps"], [
            {"start_age_s": 1, "end_age_s": 6, "wall_s": 5},
        ])
        self.assertIsNone(report["observed_window"]["cpu_delta_ms"])
        self.assertIsNone(report["memory"]["peak_game_anon_plus_swap"])
        self.assertIsNone(report["memory"]["peak_steam_anon_plus_swap"])
        self.assertIsNone(report["vfs_observations"][0]["prior_observed_age_s"])

    def test_single_sample_with_no_vfs(self):
        report = summarize(HEADER + "07:01:01 3 500 6000 300 100 - - 500 10 - - - - /test 0-3\n")
        self.assertEqual(report["samples"], 1)
        self.assertEqual(report["observed_window"]["wall_s"], 0)
        self.assertEqual(report["observed_window"]["cpu_delta_ms"], 0)
        self.assertEqual(report["vfs_observations"], [])
        self.assertEqual(report["phases"], [])
        self.assertIsNone(report["coverage"]["max_sample_gap_s"])
        self.assertIsNone(report["coverage"]["unobserved_vfs_groups"])

    def test_reject_conflicting_or_invalid_readings(self):
        first = "07:01:01 3 500 6000 300 100 - - 500 10 2 0.1 - - /test 0-3\n"
        second = "07:01:06 8 600 6500 400 100 - - 600 11 3 0.2 - - /test 0-3\n"
        for data, message in (
            (HEADER + first + first.replace(" 500 10", " 600 10"), "conflicting samples"),
            (HEADER + second + first, "age_s decreased"),
            (HEADER + first + second.replace(" 600 11 ", " 499 11 "), "cpu_ms decreased"),
            (HEADER + first + second.replace(" 600 11 ", " 600 9 "), "runnable_ms decreased"),
            (HEADER + first + second.replace(" 3 0.2 ", " 1 0.2 "), "vfs_done decreased"),
            (HEADER + first.replace(" 2 0.1 ", " 0 0.1 "), "requires a positive vfs_done"),
            (HEADER + first.replace(" 2 0.1 ", " 2 NaN "), "invalid vfs_last_s"),
            (HEADER + first.replace(" 3 500 ", " - 500 "), "invalid age_s"),
            (HEADER + first + "07:01:06 8\n", "expected 16 watch columns"),
            (HEADER, "at least one complete watch sample"),
            (first, "expected the watch header"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                summarize(data)

    def test_cli_orders_inputs_without_copying_private_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "private-filename.log"
            second = Path(tmp) / "other-private-filename.log"
            sample = "17:01:01 3 500 6000 300 100 - - 500 10 0 - - - /private-cpuset 0-3\n"
            first.write_text(HEADER + sample, encoding="utf-8")
            second.write_text(HEADER + sample.replace(" 3 500 ", " 5 500 "), encoding="utf-8")
            cmd = [sys.executable, "-B", str(SCRIPT)]
            result = subprocess.run(cmd + [str(first), str(second)], capture_output=True,
                                    check=True, text=True)
            self.assertEqual([(row["input_number"], row["observed_window"]["start_age_s"])
                              for row in json.loads(result.stdout)], [(1, 3), (2, 5)])
            self.assertNotIn("private", result.stdout)
            self.assertNotIn("17:01:01", result.stdout)

            second.write_text(HEADER + sample.replace(" 500 10 ", " private-counter 10 "),
                              encoding="utf-8")
            result = subprocess.run(cmd + [str(first), str(second)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("input 2: line 2: invalid cpu_ms", result.stderr)
            self.assertNotIn("private", result.stderr)
            self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
