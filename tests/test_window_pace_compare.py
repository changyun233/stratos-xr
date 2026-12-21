import csv
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import window_pace_compare as compare


S = compare.SECOND
MS = S // 1000
A = compare.PHASES[0]
B = compare.PHASES[1]
HEADER = compare.alloc.CHECKER["HEADER"]


def read_fixture(root, name, *, offsets=(0, 0), omitted=(), no_menu=False, exhausted=True,
                 pressure_omitted=(), pressure_value=700000, bad_hash=False, short_clock=False,
                 stop=None, no_mount=False, limit=compare.Limits()):
    folder = root / name
    folder.mkdir()
    allocation = folder / "window-alloc-100-1-0.csv"
    with allocation.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=HEADER, lineterminator="\n")
        writer.writeheader()
        for index, stamp in enumerate((stamp for stamp in range(17) if stamp not in omitted), 1):
            row = dict.fromkeys(HEADER, 0)
            after = stamp >= 11
            row.update(sample=index, timestamp_ns=stamp * S, pace_enabled=1,
                       pace_exhausted=int(after and exhausted), pace_started=int(after),
                       pace_finished=int(after), pace_reserved_ms=int(after) * 650,
                       pace_finished_ms=int(after) * 650, pace_last_finish_ns=int(after) * 11 * S,
                       ordinary_allocs=index, ordinary_alloc_B=stamp * 100, ordinary_live_B=stamp * 100,
                       ordinary_peak_B=stamp * 100, live_B=stamp * 100, peak_B=stamp * 100)
            writer.writerow(row)
    pressure = folder / "pressure.log"
    columns = ("uptime_s", *compare.pressure.GAUGES, *compare.pressure.COUNTERS)
    with pressure.open("w") as stream:
        print(*columns, file=stream)
        for stamp in range(17):
            if stamp not in pressure_omitted:
                print(f"{100 + stamp}.00", pressure_value - 2 * stamp, 300000 + stamp, 900000 - stamp,
                      *(stamp * 10 for _ in compare.pressure.COUNTERS), file=stream)
    record = dict(schema_version=1, platform="pico", clock="CLOCK_BOOTTIME", pid=1234,
                  start_ticks=9900, build_id="123", cache_state="warm",
                  process_created=dict(earliest_ns=99 * S, latest_ns=99 * S + MS),
                  menu_ready=None if no_menu else dict(earliest_ns=114 * S + 50 * MS,
                                                      latest_ns=114 * S + 100 * MS))
    boot = folder / "boot.json"
    boot.write_text(json.dumps(record))
    begin, end = (4, 9) if short_clock else (0, 16)
    anchors = {
        "schema_version": 1, "alloc_clock": "wine-qpc-ns", "pressure_clock": "CLOCK_BOOTTIME",
        "pid": 1234, "start_ticks": 9900, "alloc_file": allocation.name,
        "alloc_sha256": hashlib.sha256(allocation.read_bytes()).hexdigest(),
        "pressure_sha256": "0" * 64 if bad_hash else hashlib.sha256(pressure.read_bytes()).hexdigest(),
        "anchors": [
            {"qpc_ns": i * S, "boottime": {"earliest_ns": (100 + i) * S + offsets[0],
                                          "latest_ns": (100 + i) * S + offsets[1]}}
            for i in (begin, end)
        ],
    }
    (folder / "anchors.json").write_text(json.dumps(anchors))
    return compare.read_run(folder, boot, limit, mount_age=None if no_mount else (4 * S, 5 * S),
                            last_running_ns=stop)


class WindowPaceCompareTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_only_certain_phase_and_no_deltas_over_gaps(self):
        run = read_fixture(self.root, "base", offsets=(-5 * MS, 20 * MS),
                           omitted=(8, 9), pressure_omitted=(8, 9))
        report = compare.compare(run)["baseline"]
        p = report["phases"][A]
        self.assertEqual(p["certain_boottime_ns"], [104 * S + MS, 114 * S + 50 * MS])
        self.assertEqual(p["duration_ns"], [10 * S + 49 * MS, 11 * S + 100 * MS])
        self.assertEqual(p["pressure"]["gaps_boottime_ns"], [(107 * S, 110 * S)])
        self.assertEqual(p["pressure"]["counters"]["swapout"]["observed_delta"], 60)
        self.assertEqual(p["pressure"]["counters"]["swapout"]["valid_span_s"], 6)
        self.assertEqual(p["allocation"]["valid_span_qpc_ns"], 6 * S)
        self.assertEqual(p["allocation"]["counter_deltas"]["ordinary_alloc_B"], 600)
        self.assertEqual(p["allocation"]["gaps"][0]["qpc_ns"], [7 * S, 10 * S])
        self.assertEqual(p["allocation"]["highest_reported_new_peak_B"], 1400)
        wait = report["phases"][B]
        self.assertEqual(wait["start_boottime_ns"], [111 * S - 5 * MS, 111 * S + 20 * MS])
        self.assertEqual(wait["allocation"]["sampled_live_max_B"], 1400)
        self.assertNotIn('"pid"', json.dumps(report))

    def test_shared_support_respects_menu_uncertainty_and_unobserved_ranges(self):
        baseline = read_fixture(self.root, "base", pressure_value=600000)
        candidate = read_fixture(self.root, "other", omitted=(8, 9), pressure_omitted=(8, 9))
        result = compare.compare(baseline, candidate)["comparison"]
        p = result["phases"][A]["menu_matched"]
        self.assertEqual(result["phases"][A]["candidate_minus_baseline_duration_ns"],
                         [-S - 51 * MS, S + 51 * MS])
        self.assertEqual(len(p["pressure"]["common_relative_ns"]), 2)
        self.assertEqual(p["pressure"]["candidate_minus_baseline"]["gauges_kib"]["available_kib"]["min"],
                         100000)
        self.assertEqual(p["pressure"]["candidate_minus_baseline"]["counter_rates_per_s"]["swapout"], 0)
        self.assertEqual(len(p["allocation"]["common_relative_ns"]), 2)
        self.assertEqual(p["allocation"]["baseline"]["counter_deltas"]["ordinary_alloc_B"],
                         p["allocation"]["candidate"]["counter_deltas"]["ordinary_alloc_B"])

    def test_invalid_or_short_clock_keeps_pressure_diagnostic_and_disallows_wait_phase(self):
        for name, options in (("missing_wait_anchor", {"short_clock": True}), ("bad", {"bad_hash": True})):
            with self.subTest(name=name):
                run = read_fixture(self.root, name, **options)
                p = compare.compare(run)["baseline"]["phases"]
                self.assertGreater(p[A]["pressure"]["samples"], 0)
                self.assertEqual(p[B]["status"], "unavailable")
                self.assertIn("outside accepted", p[B]["reason"])
                covered = p[A]["allocation"]["valid_span_qpc_ns"]
                self.assertEqual(covered, 4 * S if options.get("short_clock") else 0)

    def test_no_menu_is_censored_and_does_not_prove_last_wait(self):
        baseline = read_fixture(self.root, "base")
        candidate = read_fixture(self.root, "other", no_menu=True, exhausted=False, stop=113 * S)
        result = compare.compare(baseline, candidate)
        self.assertFalse(result["candidate"]["settled_pacing_wait_observed"])
        p = result["candidate"]["phases"]
        self.assertEqual(p[A]["reason"], "missing menu-ready observation")
        self.assertEqual(p[A]["right_censored"]["pressure"]["gauges_kib"]["available_kib"]["last"]["uptime_s"], 113)
        self.assertNotIn("duration_ns", p[A])
        self.assertEqual(p[B]["reason"], "capture does not establish the final settled pacing wait")
        self.assertEqual(p[B]["start_source"], "last_observed_wait_qpc")
        self.assertEqual(p[B]["right_censored"]["certain_boottime_ns"], [111 * S, 113 * S])
        self.assertEqual(result["comparison"]["phases"][A]["status"], "unavailable")
        self.assertIn("start_matched_diagnostic", result["comparison"]["phases"][A])
        self.assertNotIn("menu_matched", result["comparison"]["phases"][A])

    def test_watch_only_provides_observed_transition_with_optional_missing_tail(self):
        header = "time age_s vfs_done vfs_last_s cpuset\n"
        third = "00:00:00 216 3 12.34 /top-app\n"
        fourth = "00:00:05 221 4 15.123 /top-app\n"
        self.assertEqual(compare.mount_age_from_watch(header + third + fourth), (216, 221))
        self.assertIsNone(compare.mount_age_from_watch(header + third + fourth.rstrip("\n")))
        with self.assertRaisesRegex(ValueError, "does not bracket"):
            compare.mount_age_from_watch(header + fourth)
        with self.assertRaisesRegex(ValueError, "went backwards"):
            compare.mount_age_from_watch(header + third + "00:00:05 221 2 5.0 /top-app\n")


if __name__ == "__main__":
    unittest.main()
