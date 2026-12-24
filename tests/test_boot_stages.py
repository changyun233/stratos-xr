from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import boot_compare as boot, boot_stages as stages


S = stages.SECOND
ORIGIN = 400 * S
WATCH = "age_s vfs_done vfs_last_s\n5 - -\n20 2 0.1\n26 3 4.5\n55 3 4.5\n62 4 35.25\n"


def bounds(first, last=None):
    return {"earliest_ns": first, "latest_ns": first if last is None else last}


def record(platform=boot.PICO, ready_s=95):
    return {
        "schema_version": 1, "platform": platform, "build_id": "27379955", "cache_state": "warm",
        "clock": stages.CLOCK, "pid": 81, "start_ticks": 40000, "process_created": bounds(ORIGIN),
        "menu_ready": bounds(ORIGIN + ready_s * S) if ready_s is not None else None,
        "manual_waits": None,
    }


def marks(click=85):
    return {"schema_version": 1, "clock": stages.CLOCK, "pid": 81, "start_ticks": 40000, "build_id": "27379955",
            "milestones": {"start_confirmed": bounds(ORIGIN + 75 * S, ORIGIN + 76 * S),
                           "start_clicked": bounds(ORIGIN + click * S)}}


class BootStagesTest(unittest.TestCase):
    def test_main_counters_use_first_poll_of_each_list(self):
        watch = ("age_s vfs_done vfs_last_s cpu_ms runnable_ms\n"
                 "10 2 1 5000 100\n20 3 2 9000 200\n30 3 2 12000 350\n40 4 19 17500 700\n")
        key = "main_between_vfs3_vfs4_polls"
        self.assertEqual(stages.analyze(record(), watch=watch)[key],
                         {"poll_ages_s": [20, 40], "cpu_ms": 8500, "runnable_ms": 500})
        self.assertIsNone(stages.analyze(record(), watch=WATCH)[key])
        for bad in ("8000", "40000"):
            with self.assertRaises(ValueError):
                stages.analyze(record(), watch=watch.replace("17500", bad))

    def test_absolute_exact_threshold_over_and_straddling(self):
        for lo, hi, verdict in ((100 * S, 100 * S, "pass"), (100 * S + 1, 100 * S + 1, "fail"),
                                (100 * S, 100 * S + 1, "unverified")):
            with self.subTest(lo=lo, hi=hi):
                data = record() | {"menu_ready": bounds(ORIGIN + lo, ORIGIN + hi)}
                row = stages.analyze(data)["absolute_100s"]
                self.assertEqual(row["verdict"], verdict)
                self.assertEqual(row["reduction_required_ns"]["max_ns"], hi - 100 * S)

    def test_manual_wait_is_included_in_both_checks(self):
        data = record(ready_s=110) | {"manual_waits": [{"start": bounds(ORIGIN + 70 * S),
                                                       "end": bounds(ORIGIN + 90 * S)}]}
        result = stages.analyze(data, host_data=record(boot.HOST, 52))
        self.assertEqual(result["pico"]["elapsed_without_manual_wait"]["max_ns"], 90 * S)
        self.assertEqual(result["absolute_100s"]["verdict"], "fail")
        self.assertEqual(result["host_2x"]["verdict"], "fail")

    def test_host_status_is_independent(self):
        for host, verdict in ((record(boot.HOST, None), "unverified"), (record(boot.HOST, 45), "fail"),
                              (record(boot.HOST, 60), "pass"), (None, "unverified"),
                              (record(boot.HOST, 60) | {"clock": "wine-qpc"}, "unverified"),
                              (record(boot.HOST, 60) | {"build_id": "123"}, "unverified"),
                              (record(boot.HOST, 60) | {"cache_state": "unknown"}, "unverified")):
            with self.subTest(verdict=verdict, host=host):
                result = stages.analyze(record(), host_data=host)
                self.assertEqual(result["absolute_100s"]["verdict"], "pass")
                self.assertEqual(result["host_2x"]["verdict"], verdict)
        result = stages.analyze(record(ready_s=125), host_data=record(boot.HOST, 75))
        self.assertEqual(result["absolute_100s"]["verdict"], "fail")
        self.assertEqual(result["host_2x"]["verdict"], "pass")

    def test_no_menu_even_after_vfs_and_start_is_unverified(self):
        result = stages.analyze(record(ready_s=None), watch=WATCH, marks=marks(), host_data=record(boot.HOST, 60))
        self.assertEqual(result["absolute_100s"]["verdict"], "unverified")
        self.assertEqual(result["host_2x"]["verdict"], "unverified")
        self.assertIsNone(result["milestones"]["menu_ready"])
        self.assertIsNone(result["stages"][-1]["duration"])
        no_created = stages.analyze(record() | {"process_created": None}, watch=WATCH)
        self.assertEqual(no_created["absolute_100s"]["verdict"], "unverified")
        self.assertIsNone(no_created["milestones"]["vfs4_completed"])

    def test_coarse_watch_and_bracketed_start_marks(self):
        result = stages.analyze(record(), watch=WATCH, marks=marks())
        self.assertEqual(result["stages"][1]["duration"], {"min_ns": 25 * S, "max_ns": 46 * S})
        self.assertEqual(result["milestones"]["vfs4_completed"]["vfs_reported_duration_ns"], 35_250_000_000)
        self.assertEqual(result["stages"][3]["duration"], {"min_ns": 9 * S, "max_ns": 10 * S})
        self.assertIsNone(result["pico"]["manual_wait"])

    def test_budget_pinpoints_first_confirmed_overrun_without_menu(self):
        watch = "age_s vfs_done vfs_last_s\n20 2 0.1\n26 3 4.5\n100 3 4.5\n106 4 80\n"
        data = record(ready_s=None) | {"process_created": bounds(ORIGIN, ORIGIN + S)}
        late_marks = marks(120)
        late_marks["milestones"]["start_confirmed"] = bounds(ORIGIN + 110 * S, ORIGIN + 111 * S)
        result = stages.analyze(data, watch=watch, marks=late_marks)
        self.assertEqual(result["absolute_100s"]["verdict"], "unverified")
        budget = result["budget_diagnostics"]
        self.assertEqual(budget["limit_ns"], 100 * S)
        self.assertEqual(budget["first_definitely_over_budget"], "start_confirmed")
        cumulative = budget["cumulative_from_process_created"]
        self.assertEqual(cumulative["vfs3_completed"]["remaining_ns"], {"min_ns": 71 * S, "max_ns": 83 * S})
        self.assertEqual(cumulative["vfs4_completed"], {
            "elapsed_ns": {"min_ns": 97 * S, "max_ns": 109 * S},
            "remaining_ns": {"min_ns": 0, "max_ns": 3 * S},
            "over_budget_ns": {"min_ns": 0, "max_ns": 9 * S},
        })
        self.assertEqual(cumulative["start_confirmed"]["over_budget_ns"], {"min_ns": 9 * S, "max_ns": 11 * S})
        self.assertIsNone(cumulative["menu_ready"])

    def test_budget_requires_origin_and_accepts_exact_limit(self):
        budget = stages.analyze(record(ready_s=100))["budget_diagnostics"]
        self.assertIsNone(budget["first_definitely_over_budget"])
        cumulative = budget["cumulative_from_process_created"]
        self.assertEqual(cumulative["menu_ready"]["over_budget_ns"], {"min_ns": 0, "max_ns": 0})
        self.assertEqual(cumulative["menu_ready"]["remaining_ns"], {"min_ns": 0, "max_ns": 0})
        data = record() | {"process_created": None}
        budget = stages.analyze(data, watch=WATCH)["budget_diagnostics"]
        self.assertIsNone(budget["first_definitely_over_budget"])
        self.assertTrue(all(item is None for item in budget["cumulative_from_process_created"].values()))

    def test_skipped_stage_and_partial_tail_do_not_fill_missing_marks(self):
        result = stages.analyze(record(), watch="age_s vfs_done vfs_last_s\n20 2 0.1\n62 4 35.25\n71 5")
        self.assertIsNone(result["milestones"]["vfs3_completed"])
        self.assertEqual(result["milestones"]["vfs4_completed"]["watch_age_s"], [20, 62])
        self.assertIn("Ignored partial final watch row", result["diagnostics"])

    def test_reject_impossible_order_wrong_identity_and_clocks(self):
        for kwargs in ({"marks": marks(70)}, {"marks": marks(98)}, {"marks": marks() | {"pid": 88}},
                       {"watch": WATCH + "70 2 0.2\n"}, {"watch": WATCH + "44 4 35.25\n"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                stages.analyze(record(), **kwargs)
        for data in (record() | {"clock": "wine-qpc"}, record() | {"pid": True},
                     record() | {"menu_ready": bounds(ORIGIN, ORIGIN + S)}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                stages.analyze(data)

    def test_cli_invalid_host_preserves_independent_pico_result(self):
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            pico = Path(directory) / "pico.json"
            host = Path(directory) / "host.json"
            pico.write_text(json.dumps(record()), encoding="utf-8")
            host.write_text('{"clock":1,"clock":2}', encoding="utf-8")
            self.assertEqual(stages.main([str(pico), "--host", str(host)]), 0)
        result = json.loads(out.getvalue())
        self.assertEqual(result["host_2x"]["verdict"], "unverified")
        self.assertIn("duplicate JSON field", result["host_2x"]["acceptance_issues"][0])


if __name__ == "__main__":
    unittest.main()
