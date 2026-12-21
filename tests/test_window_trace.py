import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import window_fps, window_trace as trace


def presents(last=100, *, step=5, skip=None):
    return [window_fps.Present(timestamp, sequence) for sequence, timestamp in enumerate(range(0, last + 1, step))
            if timestamp != skip]


def work(start, end, active=4, uid=77):
    return {"start_ns": start, "end_ns": end, "active_ns": active, "uid": uid}


def state(start, duration, *, tid=17, utid=31, pid=17, kind="Running", waker=None):
    return {"tid": tid, "utid": utid, "pid": pid, "name": f"thread {tid}", "ts": start, "dur": duration,
            "state": kind, "waker_tid": waker, "waker_name": None if waker is None else f"waker {waker}"}


class WindowTraceTest(unittest.TestCase):
    def test_computes_exact_contiguous_segments_and_preserves_gpu_uid_identity(self):
        gpu = [work(10, 20), work(20, 30), work(40, 50), work(10, 20, 2, uid=1000)]
        selection = trace.Selection(pid=17, uid=77, other_uids=(1000,))
        result = trace.analyze_windows(presents(), gpu, [state(0, 100)], (0, 100), 0, selection)
        self.assertEqual(result["rejected_windows"], [])
        first, second = result["contiguous_segments"]
        self.assertEqual((first["start_ns"], first["end_ns"], first["window_count"]), (10, 30, 2))
        self.assertEqual(first["present"]["intervals"], 4)
        self.assertEqual(first["thread_state_ns"][17], {"Running": 20})
        self.assertEqual(first["gpu_active_ns"], 8)
        self.assertIsNone(first["auxiliary_gpu_active_ns"][1000])
        self.assertEqual(result["windows"][0]["auxiliary_gpu_active_ns"][1000], 2)
        self.assertEqual((second["start_ns"], second["end_ns"]), (40, 50))

    def test_rejects_gpu_overlap_invalid_ranges_and_partial_time_selection(self):
        gpu = [work(0, 10), work(12, 24), work(22, 28), work(30, 40, 11), work(42, 51), work(54, 80)]
        selection = trace.Selection(pid=17, uid=77, start_ns=5, end_ns=60)
        result = trace.analyze_windows(presents(), gpu, [state(0, 100)], (0, 100), 0, selection)
        self.assertEqual([(row["start_ns"], row["end_ns"]) for row in result["windows"]], [(42, 51)])
        reasons = [row["reason"] for row in result["rejected_windows"]]
        self.assertEqual(reasons.count("overlapping GPU periods"), 2)
        self.assertEqual(reasons.count("GPU period lies outside the selected trace range"), 2)
        self.assertIn("invalid GPU period", reasons)
        with self.assertRaisesRegex(ValueError, "selected time range"):
            trace.analyze_windows(presents(), gpu, [state(0, 100)], (0, 54), 0, selection)

    def test_rejects_scheduler_gaps_overlaps_and_missing_threads(self):
        selection = trace.Selection(pid=17, uid=77, main_tid=18, render_tids=(19,))
        main = state(0, 80, tid=18, utid=21)
        for render in ([state(0, 14, tid=19, utid=22), state(15, 60, tid=19, utid=22)],
                       [state(0, 16, tid=19, utid=22), state(15, 60, tid=19, utid=22)], []):
            with self.subTest(render=render):
                result = trace.analyze_windows(presents(), [work(10, 40)], [main, *render], (0, 100), 0, selection)
                self.assertEqual(result["windows"], [])
                self.assertRegex(result["rejected_windows"][0]["reason"], "scheduler states do not cover")
        valid_render = [state(0, 15, tid=19, utid=22), state(15, 60, tid=19, utid=22)]
        result = trace.analyze_windows(presents(), [work(10, 40)], [main, *valid_render], (0, 100), 0, selection)
        self.assertEqual(result["windows"][0]["thread_state_ns"][19], {"Running": 30})

    def test_rejects_unbracketed_or_discontinuous_present_windows(self):
        selection = trace.Selection(pid=17, uid=77)
        result = trace.analyze_windows(presents(last=50, skip=15), [work(10, 25), work(30, 40), work(45, 60)],
                                       [state(0, 100)], (0, 100), 0, selection)
        self.assertEqual(result["windows"][0]["start_ns"], 30)
        self.assertEqual([row["reason"] for row in result["rejected_windows"]],
                         ["Present sequence is discontinuous", "Present CSV does not bracket both boundaries"])
        result = trace.analyze_windows(presents(), [work(2, 8, 4)], [state(0, 100)], (0, 100), 5, selection)
        self.assertRegex(result["rejected_windows"][0]["reason"], "bracket both boundaries")

    def test_wake_time_remains_per_thread_and_counts_across_adjacent_periods_once(self):
        selection = trace.Selection(pid=17, uid=77, render_tids=(18,), wake_min_ns=1)
        rows = [state(5, 20, kind="S", waker=90), state(25, 35),
                state(0, 10, tid=18, utid=32), state(10, 25, tid=18, utid=32, kind="S", waker=90),
                state(35, 25, tid=18, utid=32)]
        result = trace.analyze_windows(presents(), [work(5, 20), work(20, 40)], rows, (0, 100), 0, selection)
        edges = result["contiguous_segments"][0]["wake_edges"]
        self.assertEqual([(r["sleeper"]["tid"], r["count"], r["sleep_ns"]) for r in edges], [(17, 1, 20), (18, 1, 25)])
        self.assertEqual([r["presents_during_wait"] for r in edges], [{4: 1}, {5: 1}])

    def test_clock_choice_requires_snapshots_and_bounds_observed_drift(self):
        snapshots = [{"clock_name": "MONOTONIC_RAW", "min_offset_ns": "-209", "max_offset_ns": "-180"},
                     {"clock_name": "BOOTTIME", "min_offset_ns": "0", "max_offset_ns": "0"}]
        self.assertEqual(trace.clock_offset(snapshots, "MONOTONIC_RAW", 50)[0], -195)
        self.assertEqual(trace.clock_offset(snapshots, "BOOTTIME", 50)[0], 0)
        with self.assertRaisesRegex(ValueError, "lacks clock snapshots"):
            trace.clock_offset(snapshots, "MONOTONIC", 50)
        with self.assertRaisesRegex(ValueError, "offset changes"):
            trace.clock_offset(snapshots, "MONOTONIC_RAW", 1)

    def test_unattributed_worker_edges_must_connect_to_the_selected_threads(self):
        selection = trace.Selection(pid=17, uid=77, wake_min_ns=1, other_wake_min_ns=1)
        rows = [state(0, 20, kind="S", waker=40), state(20, 40),
                state(0, 20, tid=40, utid=40, pid=None, kind="S", waker=41),
                state(0, 20, tid=41, utid=41, pid=None, kind="S", waker=55),
                state(0, 20, tid=42, utid=42, pid=None, kind="S", waker=99),
                state(0, 20, tid=43, utid=43, pid=500, kind="S", waker=17)]
        report = trace.analyze_windows(presents(), [work(0, 50)], rows, (0, 100), 0, selection)
        edges = report["contiguous_segments"][0]["wake_edges"]
        self.assertEqual([(r["sleeper"]["tid"], r["waker_tid"]) for r in edges], [(17, 40), (40, 41), (41, 55)])

    def test_trace_processor_query_cli_receives_sql_comments_as_input(self):
        mock = subprocess.CompletedProcess([], 0, stdout='"ts"\n1\n', stderr="")
        sql = "-- query file header\nSELECT ts"
        with patch.object(trace.subprocess, "run", return_value=mock) as run:
            self.assertEqual(trace.query("tp", Path("x.pftrace"), sql), [{"ts": "1"}])
            self.assertEqual(run.call_args.args[0], ["tp", "query", "--format", "csv", "-f", "-", "x.pftrace"])
            self.assertEqual(run.call_args.kwargs["input"], sql)
            self.assertEqual(trace.query("tp", Path("x.pftrace"), sql, legacy=True), [{"ts": "1"}])
            self.assertEqual(run.call_args.args[0], ["tp", "--query-string", "\n" + sql, "x.pftrace"])


if __name__ == "__main__":
    unittest.main()
