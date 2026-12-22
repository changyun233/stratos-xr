from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from scripts import window_observe as observe


S = observe.SECOND
MS = S // 1000


def rows():
    initial = dict.fromkeys(observe.FIELDS, 0)
    initial.update(version=1, started_ns=100 * S, snapshot_ns=20_000)
    first = initial | dict(
        started_ns=102 * S + MS, snapshot_ns=30_000,
        flip=2, copy=1, copy_width=1, copy_pitch_only=1,
        source_stride_min=1920, source_stride_max=2048, target_stride_min=1920, target_stride_max=1920,
        fence_none=2, fence_after_poll=1, fence_ns=80, fence_max_ns=50,
        copy_ns=110, copy_max_ns=110, gl_callbacks=2, gl_draws=3, gl_uploads=1, gl_callback_ns=1200,
    )
    after_gap = first | dict(
        started_ns=106 * S + 4 * MS, snapshot_ns=50_000, flip=5, fence_none=5, fence_ns=110,
        gl_callbacks=4, gl_draws=7, gl_callback_ns=2100,
    )
    final = after_gap | dict(
        started_ns=108 * S + 5 * MS, snapshot_ns=60_000, copy=3, copy_offset=2, fence_none=7, fence_ns=150,
        copy_ns=260, gl_callbacks=5, gl_draws=9, gl_uploads=2, gl_callback_ns=2900,
    )
    return [initial, first, after_gap, final]


def csv(records):
    return "".join(",".join(str(row[key]) for key in observe.FIELDS) + "\n" for row in records)


class WindowObserveTests(unittest.TestCase):
    def test_schema_counts_timing_and_gap_attribution(self):
        result = observe.analyze(observe.read(csv(rows())))
        self.assertEqual(len(observe.FIELDS), 30)
        self.assertEqual(result["clock"], "Android System.nanoTime")
        self.assertEqual(result["capture_snapshot_count"], 4)
        self.assertEqual(result["continuous_intervals"], 2)
        self.assertEqual(result["continuous_exposure"]["duration_ns_bounds"],
                         [4 * S + 2 * MS - 70_000, 4 * S + 2 * MS + 90_000])
        self.assertTrue(result["limited_interval_evidence"])
        self.assertEqual(result["reporting_gaps"][0]["present_request_delta"], 3)
        aggregate = result["continuous_totals"]
        self.assertEqual((aggregate["flip"], aggregate["copy"]), (2, 3))
        self.assertEqual((aggregate["gl_callbacks_with_target_draw"], aggregate["gl_cpu_buffer_uploads"]), (3, 2))
        self.assertEqual(aggregate["fences"], dict.fromkeys(observe.FENCES, 0) | {"none": 4, "after_poll": 1})
        self.assertEqual(aggregate["copy_reasons"]["pitch_only"], 1)
        self.assertEqual(aggregate["timing"]["fence_including_checks"]["mean_ns_per_check_or_wait"], 24)
        self.assertEqual(aggregate["timing"]["copy_area"]["local_max_ns_bounds"], [110, 110])
        self.assertEqual(result["intervals"][-1]["timing"]["copy_area"]["local_max_ns_bounds"], [75, 110])
        self.assertEqual(result["snapshot_prepare_ns"]["p95"], 60000)
        self.assertEqual(result["stride"]["source"]["last_selected_cumulative_positive_range_px"], [1920, 2048])
        self.assertEqual(len(result["stride"]["source"]["cumulative_extrema_updates"]), 1)

    def test_requires_entire_observation_envelope_for_selected_window(self):
        records = observe.read(csv(rows()))
        next_start = records[1].start
        answer = observe.analyze(records, start_ns=records[0].start, end_ns=next_start)
        self.assertEqual(answer["complete_intervals"], 0)
        self.assertEqual(answer["skipped_boundary_intervals"], 1)
        self.assertIsNone(answer["continuous_totals"]["present_requests_per_second"])
        good = observe.analyze(records, start_ns=records[0].start, end_ns=records[1].end)
        self.assertEqual(good["complete_intervals"], 1)
        self.assertEqual(good["continuous_totals"]["present_requests"], 3)
        self.assertEqual(good["snapshot_prepare_ns"]["samples"], 2)
        late = observe.analyze(records, start_ns=records[2].start, end_ns=records[3].end)
        self.assertEqual(late["complete_intervals"], 1)
        self.assertEqual(late["stride"]["source"]["cumulative_extrema_updates"], [])

    def test_distinguishes_no_sync_from_checked_none(self):
        records = rows()[:2]
        records[-1].update(fence_none=0, fence_no_sync=2, fence_max_ns=80)
        data = observe.analyze(observe.read(csv(records)))
        timing = data["continuous_totals"]["timing"]["fence_including_checks"]
        self.assertEqual(timing["samples"], 1)
        self.assertEqual(timing["mean_ns_per_check_or_wait"], 80)

    def test_signed_overflow_in_field_derived_end_and_combined_count(self):
        for cases in (
            {"fence_ns": 1 << 63},
            {"started_ns": observe.LONG_MAX, "snapshot_ns": 1},
            {"flip": observe.LONG_MAX, "copy": 1},
        ):
            good = rows()[:2]
            good[-1].update(cases)
            with self.subTest(cases=cases), self.assertRaisesRegex(ValueError, "overflow|exceeds"):
                observe.read(csv(good))

    def test_rejects_invalid_row_deltas_and_concatenation(self):
        original = rows()
        for field, value, warning in (
            ("flip", 0, "counter reset"),
            ("started_ns", original[2]["started_ns"], "backjump"),
            ("started_ns", original[2]["started_ns"] + 2 * S, "interleaved"),
            ("copy_width", 4, "COPY reasons"),
            ("copy_ns", 420, "inconsistent copy time"),
            ("source_stride_min", 2048, "extrema reset"),
            ("gl_draws", 12, "inconsistent GL"),  # checked below without new callbacks
        ):
            invalid = rows()
            invalid[-1][field] = value
            if field == "flip":
                invalid[-1]["fence_none"] = 2
            if field == "gl_draws":
                invalid[-1]["gl_callbacks"] = invalid[-2]["gl_callbacks"]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, warning):
                observe.read(csv(invalid))
        with self.assertRaisesRegex(ValueError, "backjump"):
            observe.read(csv(original) * 2)
        advanced = [record | {"started_ns": record["started_ns"] + 20 * S} for record in original]
        with self.assertRaisesRegex(ValueError, "counter reset"):
            observe.read(csv(original + advanced))

    def test_rejects_fake_reasons_and_impossible_running_max_without_new_event(self):
        original = rows()[:2]
        for mutation, match in (
            ({"copy_offset": 1}, "COPY reasons"),
            ({"copy_pitch_only": 0, "copy_width": 0}, "COPY reasons"),
            ({"source_stride_max": 1920}, "padded source"),
            ({"fence_none": 1}, "Present and fence"),
            ({"fence_after_poll": 0, "fence_none": 0, "fence_no_sync": 3}, "fence time"),
            ({"gl_uploads": 4}, "GL callback"),
        ):
            invalid = [original[0], original[1] | mutation]
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, match):
                observe.read(csv(invalid))
        no_copy = rows()[:3]
        no_copy[-1]["copy_max_ns"] = 115
        no_copy[-1]["copy_ns"] = 116
        with self.assertRaisesRegex(ValueError, "copy time"):
            observe.read(csv(no_copy))

    def test_stride_extrema_cannot_change_with_no_new_present(self):
        existing = rows()[:2]
        impossible = existing[-1] | {"started_ns": 105 * S, "source_stride_min": 1800}
        with self.assertRaisesRegex(ValueError, "changed without enough Present"):
            observe.read(csv(existing + [impossible]))

    def test_strict_format_and_cli_returns_insufficient_coverage(self):
        proper = csv(rows())
        for invalid in (
            proper.rstrip("\n"),
            "\n" + proper,
            proper.replace("1,", "2,", 1),
            proper.replace("100000000000", "abc", 1),
            proper.replace(",20000\n", ",20000,0\n", 1),
            proper.replace(",20000\n", ",020000\n", 1),
        ):
            with self.subTest(invalid=invalid[:24]), self.assertRaises(ValueError):
                observe.read(invalid)
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "session.csv"
            path.write_text(proper, encoding="ascii")
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(observe.main([
                    str(path), "--start-ns", str(rows()[1]["started_ns"]),
                    "--end-ns", str(rows()[2]["started_ns"] + rows()[2]["snapshot_ns"]),
                ]), 2)
            self.assertEqual(json.loads(out.getvalue())["continuous_intervals"], 0)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                observe.main([str(path), str(path)])


if __name__ == "__main__":
    unittest.main()
