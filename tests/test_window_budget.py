from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from scripts import boot_compare, window_budget as budget, window_pressure as pressure


BUDGET = " ".join(budget.BUDGET_FIELDS) + "\n"
PRESSURE = "uptime_s available_kib gfx_total_kib scan_direct swapout budget_inode budget_bytes\n"
RESET_PRESSURE = PRESSURE + (
    "102.00 4000 200 0 0 9 1000\n"
    "103.00 3900 220 0 0 9 150\n"
    "104.00 3500 230 0 0 9 750\n"
    "105.00 3000 240 18 25 9 90\n"
    "106.00 1000 300 31 50 9 130\n"
    "107.00 900 309 31 60 9 130\n"
    "108.00 950 310 31 65 9 130\n"
    "109.00 750 315 39 84 9 180\n"
)
RESET_BUDGET = BUDGET + (
    "9 20 begin - - - - -\n"
    "9 60 alloc 3 1024 1 - -\n"
    "9 90 heap 0 - 1200 900 2\n"
    "9 100 alloc 3 5504 6 - -\n"
    "9 130 heap 0 - 1200 800 11\n"
    "9 140 alloc 4 2048 2 - -\n"
    "9 155 free 3 - 4 - -\n"
    "9 180 heap 0 - 1200 760 9\n"
)
KIB = 1024
MIB = KIB * KIB
ROOT = Path(__file__).resolve().parents[1]


def pace_logs(groups):
    """Build numeric and pressure logs with one real offset bracket per group."""
    offset, previous = 20, 100
    events = [BUDGET, "9 20 begin - - - - -\n"]
    samples = [PRESSURE, "100.00 4000 200 0 0 9 1000\n"]
    for uptime, requests in groups:
        for tick in range(previous + 1, uptime):
            samples.append(f"{tick}.00 3900 200 0 0 9 {offset}\n")
        for size_mib in requests:
            offset += 10
            events.append(f"9 {offset} alloc 0 {size_mib * KIB} 0 - -\n")
        samples.append(f"{uptime}.00 3900 200 0 0 9 {offset}\n")
        previous = uptime
    return "".join(events), "".join(samples)


class WindowBudgetTest(unittest.TestCase):
    def analyze(self, text=RESET_BUDGET, samples=RESET_PRESSURE, expected=None):
        inode, events, _, _ = budget.read_budget(text)
        pressure_rows, marks, _ = budget.read_pressure(samples)
        created = boot_compare.Bounds(100 * pressure.SECOND, 100 * pressure.SECOND + 9_999_999)
        return budget.analyze(pressure_rows, marks, inode, events, created, 2_500_000_000, expected)

    def test_uses_last_same_inode_truncation_and_right_inclusive_line_ends(self):
        result = self.analyze(expected=(750, 90))
        self.assertEqual(result["epoch"]["kind"], "truncation")
        self.assertEqual(result["epoch"]["older_pressure_samples"], 3)
        init, growth, quiet, last = result["windows"]
        self.assertEqual((init["before"]["size_bytes"], init["after"]["size_bytes"]), (750, 90))
        self.assertEqual(init["event_end_byte_lower_exclusive"], 0)
        self.assertEqual(init["after"]["age_s"], [4.990000001, 5.009999999])
        self.assertEqual([e["end_byte"] for e in init["events"]], [20, 60, 90])
        self.assertEqual([e["end_byte"] for e in growth["events"]], [100, 130])
        self.assertEqual(growth["pressure"]["metrics"]["scan_direct"]["observed_delta"], 13)
        self.assertEqual(growth["pressure"]["metrics"]["swapout"]["observed_delta"], 25)
        self.assertEqual(quiet["kind"], "no-growth")
        self.assertEqual(quiet["events"], [])
        self.assertEqual(quiet["pressure"]["metrics"]["swapout"]["observed_delta"], 15)
        self.assertEqual(last["latest_observed_type_totals_mib"], {3: 4, 4: 2})
        self.assertEqual(last["latest_observed_heaps"][0]["usage_mib"], 9)
        summary = result["observed_in_pressure_prefix"]
        self.assertEqual(summary["sum_observed_type_totals_mib"], 6)
        self.assertEqual(summary["types"][3]["peak_total_mib"], 6)
        self.assertEqual(summary["types"][3]["free_events"], 1)
        self.assertEqual(summary["types"][3]["largest_successful_allocation"]["size_kib"], 5504)
        self.assertEqual(summary["heaps"][0]["peak_usage"]["usage_mib"], 11)
        self.assertEqual(summary["heaps"][0]["latest"]["total_mib"], 1200)
        with self.assertRaisesRegex(ValueError, "expected same-inode truncation"):
            self.analyze(expected=(1000, 150))

    def test_reports_uncovered_offsets_and_numeric_events_without_a_pressure_bound(self):
        partial = RESET_BUDGET.split("9 140", 1)[0] + "9 140 all"
        report = self.analyze(text=partial)
        self.assertEqual(report["windows"][-1]["export_coverage"], "beyond-exported-offset")
        self.assertEqual(report["windows"][-1]["latest_observed_type_totals_mib"], {3: 6})
        self.assertEqual(report["exported_through_end_byte"], 130)
        self.assertTrue(budget.read_budget(partial)[2])
        shorter_pressure = RESET_PRESSURE.split("109.00", 1)[0]
        report = self.analyze(samples=shorter_pressure)
        self.assertEqual([event["end_byte"] for event in report["events_beyond_last_pressure_size"]], [140, 155, 180])
        self.assertNotIn(4, report["observed_in_pressure_prefix"]["types"])
        self.assertIn(4, report["numeric_export_summary"]["types"])

    def test_gap_missing_marks_and_trailing_pressure_are_explicit(self):
        samples = PRESSURE + ("102.00 4000 220 1 10 9 90\n"
                              "103.00 3900 220 3 15 - -\n"
                              "106.00 2800 330 13 40 9 130\n"
                              "107.00 2700 331 14 41 - -\n")
        report = self.analyze(samples=samples)
        self.assertEqual(report["epoch"]["kind"], "start-unobserved")
        self.assertEqual(report["windows"][0]["event_alignment"], "left-unbounded")
        interval = report["windows"][1]
        self.assertEqual(interval["missing_file_samples"], 1)
        self.assertEqual(interval["event_alignment"], "gap")
        self.assertEqual(len(interval["pressure"]["gaps"]), 1)
        self.assertEqual(interval["pressure"]["metrics"]["scan_direct"]["observed_delta"], 2)
        self.assertEqual(report["epoch"]["trailing_pressure_samples_without_file_mark"], 1)
        self.assertEqual(report["pressure_after_last_file_mark"]["metrics"]["swapout"]["observed_delta"], 1)

    def test_last_begin_drops_earlier_rows_and_does_not_claim_prefix_coverage(self):
        rows = BUDGET + ("9 20 begin - - - - -\n"
                         "9 60 alloc 0 999999 999 - -\n"
                         "9 100 begin - - - - -\n"
                         "9 150 alloc 0 4 0 - -\n")
        _, _, _, discarded = budget.read_budget(rows)
        self.assertEqual(discarded, 2)
        report = self.analyze(text=rows)
        self.assertEqual(report["windows"][0]["export_coverage"], "before-selected-begin")
        self.assertEqual(report["observed_in_pressure_prefix"]["types"][0]["largest_successful_allocation"]["size_kib"], 4)

    def test_rejects_conflicting_inode_malformed_offsets_and_partial_metadata(self):
        changed = RESET_PRESSURE + "110.00 750 315 40 90 10 12\n"
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.analyze(samples=changed)
        with self.assertRaisesRegex(ValueError, "strictly increase"):
            budget.read_budget(RESET_BUDGET + "9 180 alloc 0 4 0 - -\n")
        with self.assertRaisesRegex(ValueError, "invalid fields"):
            budget.read_budget(RESET_BUDGET + "9 190 alloc 0 - 0 - -\n")
        with self.assertRaisesRegex(ValueError, "both missing"):
            budget.read_pressure(RESET_PRESSURE + "110.00 750 315 40 90 - 12\n")

    def test_cli_tolerates_an_unterminated_last_row_and_validates_epoch(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "budget.log"
            pressure_path = root / "pressure.log"
            path.write_text(RESET_BUDGET)
            pressure_path.write_text(RESET_PRESSURE + "110.00 750")
            args = [str(path), str(pressure_path), "--expect-truncation"]
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(budget.main(args + ["750", "90"]), 0)
            result = json.loads(output.getvalue())
            self.assertTrue(result["ignored_unterminated_pressure_row"])
            self.assertEqual(result["epoch"]["last"]["size_bytes"], 180)
            with redirect_stderr(StringIO()) as error:
                self.assertEqual(budget.main(args + ["751", "90"]), 2)
            self.assertIn("expected same-inode truncation", error.getvalue())

    def test_pace_single_request_boundaries_and_saturated_tail(self):
        for size, charged, wait in ((480, 0, 0), (544, 64, 0), (545, 65, 11), (2304, 1568, 750)):
            with self.subTest(size_mib=size):
                numeric, samples = pace_logs(((101, (size,)),))
                replay = budget.replay_pace(self.analyze(numeric, samples))
                self.assertEqual(replay["charged_kib"], charged * KIB)
                self.assertEqual(replay["total_requested_sleep_ms"], wait)
        numeric, samples = pace_logs(((101, (2304,)), (102, (64,))))
        replay = budget.replay_pace(self.analyze(numeric, samples))
        groups = replay["allocation_groups"]
        self.assertEqual([g["charged_kib"] for g in groups], [1568 * KIB, 0])
        self.assertEqual([g["requested_sleep_ms"] for g in groups], [750, 0])

    def test_cli_pace_replay_requires_the_last_allocation_to_be_bracketed(self):
        numeric, samples = pace_logs(((101, (480,)), (102, (64, 1))))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            budget_file, pressure_file = root / "budget.log", root / "pressure.log"
            budget_file.write_text(numeric)
            pressure_file.write_text(samples)
            args = [str(budget_file), str(pressure_file), "--pace-replay"]
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(budget.main(args), 0)
            replay = json.loads(output.getvalue())["pace_replay"]
            first, last = replay["allocation_groups"]
            self.assertEqual(first["before"]["size_bytes"], 1000)
            self.assertEqual(first["charged_kib"], 0)
            self.assertEqual(last["after"]["size_bytes"], 50)
            self.assertEqual(last["requested_sleep_ms"], 11)
            pressure_file.write_text("".join(samples.splitlines(keepends=True)[:-1]))
            with redirect_stderr(StringIO()) as errors:
                self.assertEqual(budget.main(args), 2)
            self.assertIn("complete numeric prefix and contiguous file brackets", errors.getvalue())

    def test_pace_replay_matches_c_header_across_continuous_and_sparse_groups(self):
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("C compiler unavailable for pace differential check")
        groups = ((101, (479, 65, 64)), (102, (64, 64)), (106, (64, 64)), (107, (1280, 100)))
        numeric, samples = pace_logs(groups)
        replay = budget.replay_pace(self.analyze(numeric, samples))
        windows = replay["allocation_groups"]
        self.assertEqual([w["requested_sleep_ms"] for w in windows], [667, 1000, 667, 750])

        patch = (ROOT / "patches/vkd3d-proton/window-pace.patch").read_text()
        _, marker, remainder = patch.partition("+++ b/libs/vkd3d/window_pace.h\n")
        self.assertTrue(marker)
        header = "\n".join(line[1:] for line in remainder.split("\n--- ", 1)[0].splitlines()
                           if line.startswith("+")) + "\n"
        driver = r"""
#include <inttypes.h>
#include <stdio.h>
#include "window_pace.h"

int main(void)
{
    struct window_pace pace = {0};
    uint64_t now = 0, arrival, size;
    while (scanf("%" SCNu64 " %" SCNu64, &arrival, &size) == 2)
    {
        if (now < arrival) now = arrival;
        uint32_t wait_ms = window_pace_reserve(&pace, now, size);
        now += wait_ms * UINT64_C(1000000);
        printf("%" PRIu32 " %" PRIu64 " %" PRIu64 "\n", wait_ms, now, pace.bytes);
    }
    return 0;
}
"""
        inputs = "".join(f"{uptime * pressure.SECOND} {size * MIB}\n"
                         for uptime, requests in groups for size in requests)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "window_pace.h").write_text(header)
            executable = root / "replay"
            subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", str(root),
                            "-xc", "-", "-o", str(executable)], input=driver, text=True, check=True)
            output = subprocess.check_output([str(executable)], input=inputs, text=True)
        self.assertEqual(len(output.splitlines()), sum(len(requests) for _, requests in groups))
        records = iter(tuple(map(int, line.split())) for line in output.splitlines())
        previous_charged = 0
        for actual, (uptime, requests) in zip(windows, groups, strict=True):
            rows = [next(records) for _ in requests]
            charged = max(0, rows[-1][2] - 480 * MIB) // KIB
            self.assertEqual(actual["charged_kib"], charged - previous_charged)
            previous_charged = charged
            self.assertEqual(actual["requested_sleep_ms"], sum(row[0] for row in rows))
            self.assertEqual(actual["delayed_requests"], sum(row[0] > 0 for row in rows))
            self.assertEqual(actual["last_admission_delay_ms"], (rows[-1][1] - uptime * pressure.SECOND) / 1_000_000)


if __name__ == "__main__":
    unittest.main()
