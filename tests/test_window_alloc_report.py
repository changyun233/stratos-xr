from contextlib import redirect_stdout
import csv
import hashlib
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import window_alloc_report as report, window_pressure as pressure


S = report.SECOND
MS = S // 1000


def sample(index, seconds, allocated, freed, peak, *, exhausted=False, final=False):
    row = dict.fromkeys(report.CHECKER["HEADER"], 0)
    row.update(timestamp_ns=seconds * S, sample=index, final=int(final), pace_enabled=1,
               pace_exhausted=int(exhausted), pace_started=2, pace_finished=1 + int(exhausted),
               pace_pending=1 - int(exhausted), pace_reserved_ms=4,
               pace_finished_ms=2 + 2 * int(exhausted), pace_last_finish_ns=(19 if exhausted else 9) * S,
               live_B=allocated - freed + 25, peak_B=peak + 25,
               ordinary_allocs=index, ordinary_frees=index - 1, ordinary_alloc_B=allocated,
               ordinary_free_B=freed, ordinary_live_B=allocated - freed, ordinary_peak_B=peak,
               chunk_allocs=1, chunk_alloc_B=20, chunk_live_B=20, chunk_peak_B=20,
               import_allocs=1, import_alloc_B=5, import_live_B=5, import_peak_B=5)
    return row


def csv_text(rows):
    result = StringIO()
    writer = csv.DictWriter(result, fieldnames=report.CHECKER["HEADER"])
    writer.writeheader()
    writer.writerows(rows)
    return result.getvalue()


class WindowAllocReportTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        self.alloc = directory / "window-alloc-100-1-700.csv"
        self.pressure = directory / "pressure.log"
        self.boot = directory / "boot.json"
        self.evidence = directory / "clock.json"
        self.alloc.write_bytes(csv_text([
            sample(1, 10, 100, 0, 100),
            sample(2, 11, 270, 110, 250),
            sample(3, 12, 270, 130, 250),
            sample(4, 20, 440, 140, 400, exhausted=True),
            sample(5, 21, 460, 200, 400, exhausted=True),
            sample(6, 22, 460, 210, 400, exhausted=True, final=True),
        ]).encode("ascii"))
        self.write_pressure()
        self.boot.write_text(json.dumps({"schema_version": 1, "platform": "pico", "clock": "CLOCK_BOOTTIME",
                                        "pid": 300, "start_ticks": 10900,
                                        "process_created": {"earliest_ns": 109 * S, "latest_ns": 109 * S + 10 * MS}}))

    def write_pressure(self, skip=()):
        lines = [" ".join(("uptime_s", *pressure.GAUGES, *pressure.COUNTERS))]
        for step in range(432, 493):
            uptime = step / 4
            if uptime in skip:
                continue
            lines.append(f"{uptime:.2f} {3000000 - step * 1000} {step * 100} 900000 " +
                         " ".join(str(step + i) for i in range(len(pressure.COUNTERS))))
        self.pressure.write_text("\n".join(lines) + "\n")

    def anchors(self, *pairs):
        values = {"schema_version": 1, "alloc_clock": report.QPC, "pressure_clock": report.BOOTTIME,
                  "pid": 300, "start_ticks": 10900, "alloc_file": self.alloc.name,
                  "alloc_sha256": hashlib.sha256(self.alloc.read_bytes()).hexdigest(),
                  "pressure_sha256": hashlib.sha256(self.pressure.read_bytes()).hexdigest(), "anchors": []}
        for qpc_ms, offset_ms in pairs:
            values["anchors"].append({"qpc_ns": qpc_ms * MS, "boottime": {
                "earliest_ns": (qpc_ms + offset_ms - 10) * MS, "latest_ns": (qpc_ms + offset_ms + 10) * MS}})
        self.evidence.write_text(json.dumps(values))
        return values

    def test_unanchored_report_keeps_both_clock_domains_separate(self):
        data = report.analyze(self.alloc, self.pressure, self.boot)
        alloc = data["allocation"]
        self.assertEqual(alloc["by_kind"]["ordinary"]["peak_B"], 400)
        self.assertEqual((alloc["peak_B"], alloc["sampled_live_max_B"]), (425, 325))
        self.assertEqual(alloc["events"]["pace_exhaustion"]["qpc_bounds_ns"], [12 * S, 20 * S])
        self.assertTrue(alloc["teardown_observed"])
        self.assertEqual(alloc["sampling_gaps"][0]["span_ns"], 8 * S)
        self.assertEqual(data["pressure"]["clock"], "CLOCK_BOOTTIME")
        self.assertIn("missing same-run", data["alignment"]["rejection_reason"])
        self.assertNotIn("windows", data["alignment"])

    def test_anchors_align_only_partial_ranges_and_leave_peak_time_bounded(self):
        self.anchors((10800, 100000), (12300, 100003), (21400, 99996))
        aligned = report.analyze(self.alloc, self.pressure, self.boot, self.evidence)["alignment"]
        self.assertEqual(aligned["status"], "aligned")
        windows = aligned["windows"]
        self.assertEqual([w["qpc_bounds_ns"] for w in windows],
                         [[10800 * MS, 12 * S], [20 * S, 21400 * MS]])
        self.assertEqual(windows[0]["guaranteed_boottime_bounds_ns"], [110813 * MS, 111990 * MS])
        self.assertEqual(windows[0]["pressure"]["first"]["uptime_s"], 111)
        self.assertEqual(windows[0]["pressure"]["last"]["uptime_s"], 111.75)
        self.assertEqual(windows[0]["pressure"]["metrics"]["swapout"]["observed_delta"], 3)
        self.assertEqual(windows[0]["sampled_live_max_B"], 185)
        self.assertEqual(windows[0]["running_peak_B_at_last_sample"], 275)
        self.assertEqual(aligned["events"]["last_pace_finish"]["possible_boottime_bounds_ns"],
                         [118986 * MS, 119013 * MS])
        for name in ("total_peak", "pace_exhaustion"):
            event = aligned["events"][name]
            self.assertEqual(event["possible_boottime_bounds_ns"], [111986 * MS, 120013 * MS])
            self.assertIn("sampling gap", event["rejection_reason"])
            self.assertNotIn("pressure_before", event)

    def test_finds_pressure_samples_on_each_side_of_a_bounded_event(self):
        rows = [sample(1, 10, 30, 0, 30), sample(2, 11, 130, 20, 120), sample(3, 12, 150, 40, 130)]
        self.alloc.write_bytes(csv_text(rows).encode("ascii"))
        self.anchors((9500, 100000), (12200, 100000))
        aligned = report.analyze(self.alloc, self.pressure, self.boot, self.evidence)["alignment"]
        event = aligned["events"]["total_peak"]
        self.assertEqual(event["possible_boottime_bounds_ns"], [110990 * MS, 112010 * MS])
        self.assertEqual(event["pressure_before"]["uptime_s"], 110.75)
        self.assertEqual(event["pressure_after"]["uptime_s"], 112.25)
        self.assertNotIn("rejection_reason", event)

    def test_bad_identity_hash_clock_order_and_drift_refuse_alignment(self):
        for mutate, reason in (
            (lambda item: item.update(pid=301), "do not identify"),
            (lambda item: item.update(pressure_sha256="a" * 64), "bind both input"),
            (lambda item: item.update(alloc_clock="CLOCK_BOOTTIME"), "anchor schema"),
            (lambda item: item["anchors"].reverse(), "ordered and disjoint"),
        ):
            with self.subTest(reason=reason):
                record = self.anchors((10800, 100000), (21400, 100000))
                mutate(record)
                self.evidence.write_text(json.dumps(record))
                value = report.analyze(self.alloc, self.pressure, self.boot, self.evidence)["alignment"]
                self.assertEqual(value["status"], "unverified")
                self.assertIn(reason, value["rejection_reason"])
        self.anchors((10800, 100000), (21400, 100300))
        data = report.analyze(self.alloc, self.pressure, self.boot, self.evidence)["alignment"]
        self.assertEqual(data["status"], "unverified")
        self.assertIn("offset uncertainty", data["bridge_intervals"][0]["rejection_reason"])

    def test_long_clock_gap_and_pressure_gap_do_not_bridge(self):
        self.anchors((10800, 100000), (12300, 100000), (21400, 100000))
        data = report.analyze(self.alloc, self.pressure, self.boot, self.evidence, anchor_gap=2 * S)["alignment"]
        self.assertEqual(len(data["windows"]), 1)
        self.assertIn("clock-anchor gap", data["bridge_intervals"][1]["rejection_reason"])
        self.assertIn("not fully bounded", data["events"]["total_peak"]["rejection_reason"])

        self.write_pressure(skip=(111.25, 111.5))
        self.anchors((10800, 100000), (12300, 100000))
        data = report.analyze(self.alloc, self.pressure, self.boot, self.evidence, pressure_gap=500 * MS)["alignment"]
        system = data["windows"][0]["pressure"]
        self.assertEqual(system["selected_samples"], 2)
        self.assertEqual(len(system["gaps"]), 1)
        self.assertIsNone(system["metrics"]["swapout"]["observed_delta"])

    def test_allocator_checker_and_trailing_line_behavior(self):
        corrupt = sample(1, 10, 100, 0, 100)
        corrupt["ordinary_live_B"] = 4
        with self.assertRaisesRegex(ValueError, "inconsistent ordinary accounting"):
            report.allocation_rows(csv_text([corrupt]))
        rows, missing = report.allocation_rows(csv_text([sample(1, 10, 100, 0, 100)]) + "11000000000,2,")
        self.assertEqual(len(rows), 1)
        self.assertTrue(missing)

    def test_cli_rejects_alignment_with_json_and_reports_no_input_identifiers(self):
        with redirect_stdout(StringIO()) as printer:
            self.assertEqual(report.main([str(self.alloc), str(self.pressure), str(self.boot)]), 2)
        output = printer.getvalue()
        self.assertEqual(json.loads(output)["alignment"]["status"], "unverified")
        self.assertNotIn(str(self.alloc), output)
        self.assertNotIn(self.alloc.name, output)
        self.assertNotIn('"pid"', output)


if __name__ == "__main__":
    unittest.main()
