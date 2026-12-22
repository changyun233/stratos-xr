from contextlib import redirect_stderr, redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import window_scratch_report as scratch


S = scratch.SECOND
ALLOC_HEADER = scratch.alloc.CHECKER["HEADER"]

# Exact numeric rows asserted by tests/window-scratch/test-writer.c.
C_WRITER_FIRST = "2000000000,2,0,1,8192,2,12288,1,40000,1,65536,1,65536,0,1,0,0,0,0,0,1\n"
C_WRITER_FINAL = "7100000000,8,1,0,0,2,12288,1,40000,0,0,1,65536,0,1,0,0,0,0,0,1\n"


def allocation_rows(stamps, final=True):
    for index, stamp in enumerate(stamps, 1):
        data = dict.fromkeys(ALLOC_HEADER, 0)
        data.update(timestamp_ns=stamp, sample=index, final=int(final and index == len(stamps)))
        yield data


def capture(rows, header=scratch.HEADER):
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def scratch_fixture():
    rows = []
    peak_bytes = dict.fromkeys(scratch.POOLS, 0)
    for i, (sample, sizes) in enumerate((
        (1, (100, 0, 0)), (6, (20, 80, 0)), (11, (20, 30, 60)), (16, (20, 20, 20)), (17, (0, 0, 0)),
    )):
        row = dict(timestamp_ns=(99 + sample) * S + S // 10, alloc_sample=sample, final=int(sample == 17))
        for pool, size in zip(scratch.POOLS, sizes):
            peak_bytes[pool] = max(peak_bytes[pool], size)
            pool_columns = dict(idle=int(bool(size)), idle_B=size, peak_idle=int(bool(peak_bytes[pool])),
                                peak_idle_B=peak_bytes[pool], reuse=i if peak_bytes[pool] else 0, created=i + 1)
            row.update({f"{pool}_{key}": value for key, value in pool_columns.items()})
        rows.append(row)
    return rows


class WindowScratchReportTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.scratch_path = root / "window-scratch-17-1-1000.csv"
        self.allocation_path = root / "window-alloc-17-1-1000.csv"
        self.write()

    def write(self, *, scratch_rows=None, parent_final=True):
        rows = scratch_fixture() if scratch_rows is None else scratch_rows
        self.scratch_path.write_text(capture(rows), encoding="ascii")
        self.allocation_path.write_text(capture(
            allocation_rows(tuple(range(100 * S, 117 * S, S)), final=parent_final), ALLOC_HEADER,
        ), encoding="ascii")

    def test_c_writer_rows_validate_with_distinct_parent_accounting(self):
        self.scratch_path.write_text(capture([]) + C_WRITER_FIRST + C_WRITER_FINAL, encoding="ascii")
        stamps = [i * S for i in range(1, 8)] + [7 * S + S // 10]
        self.allocation_path.write_text(capture(allocation_rows(stamps), ALLOC_HEADER), encoding="ascii")
        report = scratch.analyze(self.scratch_path, self.allocation_path)
        self.assertEqual(report["sampled_combined_idle_peak"]["combined_idle_B"], 73728)
        self.assertEqual(report["sampled_combined_idle_peak"]["alloc_sample"], 2)
        self.assertEqual(report["sampled_combined_idle_peak"]["parent_alloc"]["live_B"], 0)
        self.assertEqual(report["latest_snapshot"]["pools"]["storage"]["peak_idle_B"], 12288)
        self.assertEqual(report["latest_snapshot"]["pools"]["uniform"]["created"], 1)
        self.assertEqual(report["termination"]["status"], "paired_final")

    def test_only_sums_simultaneous_current_bytes_and_scopes_last_window(self):
        report = scratch.analyze(self.scratch_path, self.allocation_path, tail_ns=5 * S)
        high = report["sampled_combined_idle_peak"]
        self.assertEqual(high["combined_idle_B"], 110)
        self.assertEqual(high["alloc_sample"], 11)
        self.assertEqual(high["scratch_qpc_ns"] - high["parent_alloc"]["qpc_ns"], S // 10)
        self.assertEqual(sum(p["peak_idle_B"] for p in report["latest_snapshot"]["pools"].values()), 240)
        self.assertEqual(report["latest_snapshot"]["combined_idle_B"], 0)
        self.assertEqual(report["last_window"]["sampled_combined_idle_peak"]["combined_idle_B"], 60)
        self.assertEqual(report["last_window"]["nonfinal_scratch_rows"], 1)
        self.assertEqual(report["scratch"]["unpaired_alloc_sample_ranges"], [[2, 5], [7, 10], [12, 15]])
        self.assertEqual(report["scratch"]["leading_alloc_samples_without_scratch"], 0)

    def test_marks_observed_gaps_and_early_end_without_claiming_cause(self):
        full = scratch_fixture()
        self.write(scratch_rows=[full[0], full[2]], parent_final=False)
        report = scratch.analyze(self.scratch_path, self.allocation_path)
        self.assertEqual(report["termination"]["status"], "no_teardown_observed")
        self.assertTrue(report["termination"]["right_censored"])
        self.assertEqual(report["scratch"]["unpaired_alloc_sample_ranges"], [[2, 10], [12, 17]])
        self.assertEqual(report["scratch"]["timing_gaps"][0]["span_ns"], 10 * S)
        self.assertEqual(report["scratch"]["trailing_alloc_samples_without_scratch"], 6)
        self.assertEqual(report["last_window"]["unsampled_edge_ns"][1], 5_900_000_000)

    def test_missing_scratch_final_and_header_only_are_distinct(self):
        self.write(scratch_rows=scratch_fixture()[:-1])
        report = scratch.analyze(self.scratch_path, self.allocation_path)
        self.assertEqual(report["termination"]["status"], "allocation_final_without_scratch_final")
        self.assertEqual(report["termination"]["unpaired_final_alloc_sample"], 17)
        self.write(scratch_rows=[])
        empty = scratch.analyze(self.scratch_path, self.allocation_path)
        self.assertEqual(empty["scratch"]["rows"], 0)
        self.assertEqual(empty["scratch"]["unpaired_alloc_sample_ranges"], [[1, 17]])
        self.assertIsNone(empty["sampled_combined_idle_peak"])
        self.assertIsNone(empty["last_window"]["observed_qpc_bounds_ns"])
        self.assertTrue(empty["termination"]["right_censored"])
        self.write(scratch_rows=scratch_fixture()[-1:])
        drained_only = scratch.analyze(self.scratch_path, self.allocation_path)
        self.assertEqual(drained_only["termination"]["status"], "paired_final")
        self.assertIsNone(drained_only["sampled_combined_idle_peak"])

    def test_validates_suffix_sequence_and_independent_parent_bracket(self):
        with self.assertRaisesRegex(ValueError, "same PID/device/tick suffix"):
            scratch.analyze(self.scratch_path, self.allocation_path.with_name("window-alloc-17-2-1000.csv"))
        for field, value, reason in (
            ("alloc_sample", 50, "no complete parent"),
            ("timestamp_ns", 109 * S + S // 2, "outside its parent QPC bracket"),
            ("timestamp_ns", 111 * S + S // 2, "outside its parent QPC bracket"),
        ):
            with self.subTest(field=field, value=value):
                row = scratch_fixture()[2] | {field: value}
                self.write(scratch_rows=[row])
                with self.assertRaisesRegex(ValueError, reason):
                    scratch.analyze(self.scratch_path, self.allocation_path)
        self.write(scratch_rows=[scratch_fixture()[0] | {"final": 1, "storage_idle": 0, "storage_idle_B": 0}])
        with self.assertRaisesRegex(ValueError, "teardown flag"):
            scratch.analyze(self.scratch_path, self.allocation_path)

    def test_refuses_malformed_pool_counters_duplicate_samples_and_undrained_final(self):
        for row_ix, change, reason in (
            (0, {"storage_peak_idle_B": 99}, "current or peak"),
            (0, {"storage_idle_B": 0}, "current or peak"),
            (1, {"storage_peak_idle": 3}, "current or peak"),
            (1, {"storage_peak_idle_B": 99}, "went backwards"),
            (1, {"storage_reuse": 0}, "without enough reuses"),
            (1, {"alloc_sample": 1}, "nonmonotonic"),
            (4, {"uniform_idle": 1, "uniform_idle_B": 1}, "not drained"),
            (0, {"uniform_created": 2**64}, "unsigned 64-bit"),
        ):
            with self.subTest(change=change):
                rows = scratch_fixture()
                rows[row_ix].update(change)
                with self.assertRaisesRegex(ValueError, reason):
                    scratch.scratch_rows(capture(rows))

    def test_incomplete_trailing_rows_dropped_and_parent_sequence_checked(self):
        with self.scratch_path.open("a", encoding="ascii") as stream:
            stream.write("117000000000,")
        with self.allocation_path.open("a", encoding="ascii") as stream:
            stream.write("117000000000,")
        report = scratch.analyze(self.scratch_path, self.allocation_path)
        self.assertTrue(report["scratch"]["dropped_unterminated_row"])
        self.assertTrue(report["allocation"]["dropped_unterminated_row"])
        parents = list(allocation_rows((100 * S, 101 * S, 102 * S)))
        del parents[1]
        self.allocation_path.write_text(capture(parents, ALLOC_HEADER), encoding="ascii")
        with self.assertRaisesRegex(ValueError, "nonconsecutive"):
            scratch.analyze(self.scratch_path, self.allocation_path)

    def test_cli_reports_last_window_and_refuses_invalid_window(self):
        args = [str(self.scratch_path), str(self.allocation_path), "--last-seconds"]
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(scratch.main(args + ["5.0"]), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["last_window"]["requested_duration_ns"], 5 * S)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            scratch.main(args + ["0"])


if __name__ == "__main__":
    unittest.main()
