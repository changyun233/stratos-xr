from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from scripts import boot_compare as boot


SECOND = 1_000_000_000


def bounds(earliest, latest=None):
    return {"earliest_ns": earliest, "latest_ns": earliest if latest is None else latest}


def observation(platform, menu, *, origin=0, build="27379955", cache="warm", waits=()):
    return {
        "schema_version": 1,
        "platform": platform,
        "build_id": build,
        "cache_state": cache,
        "process_created": bounds(origin),
        "menu_ready": menu,
        "manual_waits": list(waits) if waits is not None else None,
    }


def evaluate(host, pico):
    return boot.compare(boot.read_run(host, boot.HOST), boot.read_run(pico, boot.PICO))


class BootComparisonTest(unittest.TestCase):
    def setUp(self):
        self.host = observation(boot.HOST, bounds(100 * SECOND, 104 * SECOND))

    def test_exact_threshold_passes_and_one_nanosecond_over_fails(self):
        duration = 2**60
        host = observation(boot.HOST, bounds(duration))
        for pico_ns, verdict in ((2 * duration, "pass"), (2 * duration + 1, "fail")):
            with self.subTest(pico_ns=pico_ns):
                pico = observation(boot.PICO, bounds(pico_ns))
                self.assertEqual(evaluate(host, pico)["verdict"], verdict)

    def test_independent_clocks_and_conservative_bounds(self):
        self.host["process_created"] = bounds(20 * SECOND, 21 * SECOND)
        self.host["menu_ready"] = bounds(120 * SECOND, 125 * SECOND)
        pico = observation(boot.PICO, bounds(510 * SECOND, 518 * SECOND), origin=320 * SECOND)
        report = evaluate(self.host, pico)
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(report["host"]["elapsed"], {"min_ns": 99 * SECOND, "max_ns": 105 * SECOND})
        self.assertEqual(report["pico"]["elapsed"], {"min_ns": 190 * SECOND, "max_ns": 198 * SECOND})
        self.assertAlmostEqual(report["observed_elapsed_ratio"]["min"], 190 / 105)
        self.assertEqual(report["observed_elapsed_ratio"]["max"], 2)

    def test_interval_straddling_threshold_is_unverified(self):
        pico = observation(boot.PICO, bounds(190 * SECOND, 220 * SECOND))
        report = evaluate(self.host, pico)
        self.assertEqual(report["verdict"], "unverified")
        self.assertIn("do not resolve", report["acceptance_issues"][0])
        self.assertLess(report["observed_elapsed_ratio"]["min"], 2)
        self.assertGreater(report["observed_elapsed_ratio"]["max"], 2)

    def test_report_manual_wait_without_excluding_it_from_acceptance(self):
        waits = [
            {"start": bounds(10 * SECOND, 12 * SECOND), "end": bounds(40 * SECOND, 43 * SECOND)},
            {"start": bounds(160 * SECOND, 161 * SECOND), "end": bounds(180 * SECOND)},
        ]
        pico = observation(boot.PICO, bounds(215 * SECOND, 221 * SECOND), waits=waits)
        report = evaluate(self.host, pico)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["pico"]["manual_wait"], {"min_ns": 47 * SECOND, "max_ns": 53 * SECOND})
        self.assertEqual(report["pico"]["elapsed_without_manual_wait"], {"min_ns": 162 * SECOND, "max_ns": 174 * SECOND})
        self.assertLess(report["observed_ratio_without_manual_wait"]["max"], 2)

    def test_unknown_manual_wait_preserves_wall_clock_comparison(self):
        pico = observation(boot.PICO, bounds(180 * SECOND), waits=None)
        report = evaluate(self.host, pico)
        self.assertEqual(report["verdict"], "pass")
        self.assertIsNone(report["pico"]["elapsed_without_manual_wait"])
        self.assertIsNone(report["observed_ratio_without_manual_wait"])

    def test_build_and_cache_mismatch_preserve_descriptive_ratio(self):
        pico = observation(boot.PICO, bounds(180 * SECOND), build="27142086", cache="cold")
        report = evaluate(self.host, pico)
        self.assertEqual(report["verdict"], "unverified")
        self.assertEqual(len(report["acceptance_issues"]), 2)
        self.assertEqual(report["observed_elapsed_ratio"]["max"], 1.8)

    def test_missing_host_menu_does_not_use_vfs_milestone(self):
        self.host["menu_ready"] = None
        self.host["vfs_completed"] = bounds(62 * SECOND)
        pico = observation(boot.PICO, bounds(180 * SECOND))
        report = evaluate(self.host, pico)
        self.assertEqual(report["verdict"], "unverified")
        self.assertIn("full interactive main menu", report["acceptance_issues"][0])
        self.assertIsNone(report["host"]["elapsed"])
        self.assertIsNone(report["observed_elapsed_ratio"])

    def test_reject_invalid_bounds_and_double_counted_waits(self):
        cases = (
            {"menu_ready": bounds(True)},
            {"menu_ready": bounds(2**64)},
            {"menu_ready": bounds(3, 1)},
            {"process_created": bounds(105 * SECOND)},
            {"manual_waits": [{"start": bounds(50 * SECOND), "end": bounds(10 * SECOND)}]},
            {"manual_waits": [{"start": bounds(50 * SECOND), "end": bounds(101 * SECOND)}]},
            {"manual_waits": [{"start": bounds(30 * SECOND), "end": bounds(50 * SECOND)},
                              {"start": bounds(40 * SECOND), "end": bounds(60 * SECOND)}]},
        )
        for additions in cases:
            with self.subTest(additions=additions), self.assertRaises(ValueError):
                boot.read_run(self.host | additions, boot.HOST)

    def test_cli_reports_ranges_and_rejects_duplicate_key(self):
        pico = observation(boot.PICO, bounds(190 * SECOND, 199 * SECOND))
        stdout, stderr = StringIO(), StringIO()
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(stdout), redirect_stderr(stderr):
            host_file, pico_file = Path(directory) / "host.json", Path(directory) / "pico.json"
            host_file.write_text(json.dumps(self.host), encoding="utf-8")
            pico_file.write_text(json.dumps(pico), encoding="utf-8")
            self.assertEqual(boot.main([str(host_file), str(pico_file)]), 0)
            self.assertEqual(json.loads(stdout.getvalue())["pico"]["elapsed"]["max_ns"], 199 * SECOND)
            host_file.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
            self.assertEqual(boot.main([str(host_file), str(pico_file)]), 2)
        self.assertIn("duplicate JSON field", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
