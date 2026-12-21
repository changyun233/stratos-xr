from contextlib import redirect_stderr, redirect_stdout
import csv
import hashlib
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import window_blit as blit, window_fps as fps, window_wsi as wsi


STREAM = "1392-1-26207412"
BUCKET = 1000
REQUESTS = 62


def gpu_lines(samples):
    return "".join(f"Window blit request {request}: {duration} GPU ns.\n" for request, duration in samples)


class WindowBlitTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wsi_path = self.root / f"window-wsi-{STREAM}.csv"
        self.gpu_path = self.root / "blit.log"
        self.gpu_path.write_text("")

    def fixture(self, *, count=4, failed=(), final_partial=False):
        rows, present = [], [fps.VKD3D_HEADER]
        for i in range(count):
            start, end = i * BUCKET, (i + 1) * BUCKET
            first, last = i * REQUESTS + 1, (i + 1) * REQUESTS
            success = 0
            for request in range(first, last + 1):
                if request not in failed:
                    stamp = start + (request - first + 1) * BUCKET // REQUESTS
                    present.append(f"{request},{stamp},1920,1080,1920,1080")
                    success += 1
            row = dict.fromkeys(wsi.COLUMNS, 0)
            row.update(start_ns=start, end_ns=end, role="queue", partial=int(final_partial and i == count - 1),
                       first_request=first, last_request=last, requests=REQUESTS, successful_present=success,
                       sync1=REQUESTS, fifo=success, total_calls=REQUESTS)
            rows.append(row)
        with self.wsi_path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=wsi.COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        return "\n".join(present) + "\n"

    def scene(self, label, start, end, present, *, stream=STREAM, pid=8004, clock=fps.VKD3D_CLOCK):
        folder = self.root / label
        folder.mkdir()
        trace = folder / f"window-present-{stream}.csv"
        trace.write_text(present)
        path = folder / "scene.json"
        path.write_text(json.dumps({"schema_version": 1, "source": "vkd3d-present", "scene": label,
                                    "start_ns": start, "end_ns": end, "pid": pid, "timestamp_clock": clock,
                                    "timestamp_file_sha256": hashlib.sha256(trace.read_bytes()).hexdigest()}))
        return path

    def analyze(self, *scenes):
        return blit.analyze(self.gpu_path, self.wsi_path, STREAM, scenes)["scenes"]

    def test_scene_metrics_exclude_boundary_failed_and_partial_requests(self):
        present = self.fixture(failed=(124,), final_partial=True)
        menu = self.scene("main-menu", 500, 3000, present)
        flight_map = self.scene("free-flight-map", 2000, 4000, present)
        self.gpu_path.write_text(gpu_lines([(217, 99), (155, 30), (124, 999), (31, 999), (93, 10)]))

        menu_result, map_result = self.analyze(menu, flight_map)

        self.assertEqual(menu_result["included_bounds_ns"], [1000, 3000])
        self.assertEqual(menu_result["covered_ns"], 2000)
        self.assertEqual(menu_result["uncovered_ns"], 500)
        self.assertEqual(menu_result["excluded_overlapping_buckets"], 1)
        self.assertEqual(menu_result["scheduled_sample_requests"], 4)
        self.assertEqual(menu_result["excluded_without_successful_present"], 1)
        self.assertEqual(menu_result["expected_paired_samples"], 3)
        self.assertEqual(menu_result["missing_gpu_samples"], 1)
        self.assertEqual(menu_result["count"], 2)
        self.assertEqual((menu_result["median_ns"], menu_result["p95_ns"], menu_result["average_ns"]), (20, 30, 20))
        self.assertIsNone(menu_result["rejection_reason"])
        self.assertEqual(map_result["count"], 1)
        self.assertEqual(map_result["median_ns"], 30)
        self.assertEqual(map_result["included_bounds_ns"], [2000, 3000])
        self.assertEqual(map_result["excluded_overlapping_buckets"], 1)

    def test_nearest_rank_p95_and_cli(self):
        present = self.fixture(count=10)
        scene = self.scene("main-menu", 17, 10000, present)
        self.gpu_path.write_text(gpu_lines((i * 31, i * 10) for i in range(1, 21)))
        argv = [str(self.gpu_path), str(self.wsi_path), "--blit-source", STREAM, "--scene-json", str(scene)]
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(blit.main(argv), 0)
        result = json.loads(out.getvalue())["scenes"][0]
        self.assertEqual(result["count"], 18)
        self.assertEqual((result["median_ns"], result["p95_ns"], result["average_ns"]), (115, 200, 115))

        # At 20 samples nearest-rank P95 differs from both the maximum and interpolation.
        rows = blit.read_queue(self.wsi_path, STREAM)
        presents, _ = fps.read_presents(StringIO(present))
        durations = {i * 31: i * 10 for i in range(1, 21)}
        self.assertEqual(blit.analyze_scene(rows, durations, presents, 0, 10000)["p95_ns"], 190)

    def test_rejects_absent_wrong_or_ambiguous_identity(self):
        present = self.fixture()
        wrong = self.scene("main-menu", 1, 3000, present, stream="1392-2-26207412")
        self.assertIn("matching Wine PID, swap chain and creation tick", self.analyze(wrong)[0]["rejection_reason"])
        right = self.scene("free-flight-map", 1, 3000, present)
        changed = right.with_name(f"window-present-{STREAM}.csv")
        changed.write_text(present + "\n")
        self.assertIn("SHA-256 mismatch", self.analyze(right)[0]["rejection_reason"])
        with self.assertRaisesRegex(ValueError, "WSI filename must match"):
            blit.analyze(self.gpu_path, self.wsi_path, "1392-2-26207412", [right])
        calls = [str(self.gpu_path), str(self.wsi_path), "--scene-json", str(right)]
        with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit) as status:
            blit.main(calls)
        self.assertEqual(status.exception.code, 2)
        self.assertIn("--blit-source", err.getvalue())

    def test_absent_queries_and_insufficient_buckets_report_separate_reasons(self):
        present = self.fixture(final_partial=True)
        menu = self.scene("main-menu", 1000, 2000, present)
        flight_map = self.scene("free-flight-map", 3000, 4000, present)
        menu_result, map_result = self.analyze(menu, flight_map)
        self.assertEqual(menu_result["missing_gpu_samples"], 2)
        self.assertEqual(menu_result["count"], 0)
        self.assertIsNone(menu_result["median_ns"])
        self.assertIn("No GPU records match", menu_result["rejection_reason"])
        self.assertIn("No complete WSI queue buckets", map_result["rejection_reason"])

    def test_refuses_wrong_clock_or_queue_accounting(self):
        present = self.fixture()
        wrong_clock = self.scene("main-menu", 1000, 3000, present, clock="CLOCK_BOOTTIME")
        wrong_count = self.scene("free-flight-map", 1000, 3000, present.replace("93,1500,1920,1080,1920,1080\n", ""))
        wrong_timestamp = self.scene("c172-runway", 1000, 3000, present.replace(
            "124,2000,1920,1080,1920,1080", "124,2001,1920,1080,1920,1080"))
        results = self.analyze(wrong_clock, wrong_count, wrong_timestamp)
        self.assertIn("Wine QPC clock", results[0]["rejection_reason"])
        self.assertIn("sequence count or clock disagrees", results[1]["rejection_reason"])
        self.assertIn("sequence count or clock disagrees", results[2]["rejection_reason"])
        self.wsi_path.write_bytes(self.wsi_path.read_bytes().rstrip(b"\r\n"))
        with self.assertRaisesRegex(ValueError, "Unterminated WSI row"):
            self.analyze(wrong_count)

    def test_whitelist_accepts_reordered_queries_and_rejects_invalid_input(self):
        cases = [
            (gpu_lines([(31, 0), (31, 20)]), "Duplicate"),
            (gpu_lines([(32, 20)]), "sampling cadence"),
            (gpu_lines([(0, 20)]), "sampling cadence"),
            (gpu_lines([(31, -1)]), "Malformed"),
            (gpu_lines([(31, 2**64)]), "unsigned 64-bit"),
            (gpu_lines([(31, 20)]).rstrip(), "Unterminated"),
            ("custom prefix: " + gpu_lines([(31, 20)]), "Malformed"),
        ]
        for value, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                blit.read_gpu_samples(StringIO(value))
        input_log = gpu_lines([(62, 19), (31, 0)]).replace("\n", "\r\n")
        self.assertEqual(blit.read_gpu_samples(StringIO(input_log)), {62: 19, 31: 0})


if __name__ == "__main__":
    unittest.main()
