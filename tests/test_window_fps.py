from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
from itertools import accumulate
import json
from pathlib import Path
import tempfile
import unittest

from scripts import window_fps as fps
from tests.test_window_codec_evidence import codec_snapshot


MS = 1_000_000
GRAPHICS = "a" * 64


class PresentStatisticsTest(unittest.TestCase):
    def test_percentiles_and_extreme_stall(self):
        intervals = [10 * MS] * 75 + [30 * MS] * 24 + [3000 * MS]
        metrics = fps.measure(list(accumulate(intervals, initial=0)))
        self.assertEqual(metrics["interval_count"], 100)
        self.assertEqual(metrics["duration_ns"], sum(intervals))
        self.assertEqual(metrics["p75_frame_time_ns"], 10 * MS)
        self.assertEqual(metrics["p99_frame_time_ns"], 30 * MS)
        self.assertEqual(metrics["max_frame_time_ns"], 3000 * MS)
        self.assertAlmostEqual(metrics["average_fps"], 100 / 4.47)
        self.assertAlmostEqual(metrics["one_percent_low_fps"], 1 / 3)
        self.assertAlmostEqual(metrics["slowest_25_percent_fps"], 25 / 3.72)
        self.assertTrue(metrics["p75_meets_target"])
        self.assertFalse(metrics["slowest_25_percent_meets_target"])

    def test_target_exactly_and_one_nanosecond_slower(self):
        intervals = [25 * MS] * 27 + [27_777_777] * 2 + [27_777_778] * 7
        metrics = fps.measure(list(accumulate(intervals, initial=0)))
        self.assertEqual(metrics["slowest_25_percent_fps"], 36)
        self.assertTrue(metrics["slowest_25_percent_meets_target"])
        intervals[-1] += 1
        metrics = fps.measure(list(accumulate(intervals, initial=0)))
        self.assertFalse(metrics["slowest_25_percent_meets_target"])

    def test_round_partial_tail_count_up(self):
        metrics = fps.measure(list(accumulate([10, 20, 30, 40, 50], initial=0)))
        self.assertEqual(metrics["p75_frame_time_ns"], 40)
        self.assertEqual(metrics["p99_frame_time_ns"], 50)
        self.assertEqual(metrics["slowest_25_percent_interval_count"], 2)
        self.assertEqual(metrics["slowest_25_percent_total_ns"], 90)

    def test_plain_and_sequenced_input(self):
        for source in ("0\r\n123\r\n456", f"{fps.SEQUENCE_HEADER}\n0,14\n123,15\n456,16\n"):
            with self.subTest(source=source):
                events, _ = fps.read_presents(StringIO(source))
                self.assertEqual([event.timestamp_ns for event in events], [0, 123, 456])

    def test_invalid_input(self):
        for source in ("", "123\n", "0\n\n123\n", "0\n12.3\n", "0\n-100\n", "1\n1\n", "1\n0\n",
                       f"0\n{fps.MAX_U64 + 1}\n", f"{fps.SEQUENCE_HEADER}\n0,14\n123,16\n",
                       f"{fps.SEQUENCE_HEADER}\n0,14\n123,14\n",
                       f"{fps.VKD3D_HEADER}\n1,50,1920,1080,1920,1080\n3,90,1920,1080,1920,10"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                fps.read_presents(StringIO(source))


class WindowAcceptanceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def trace(self, timestamps, name="present.csv", buffer_size=(1920, 1080), sequences=None):
        path = self.root / name
        buffer_width, buffer_height = buffer_size
        if sequences is None:
            sequences = range(len(timestamps))
        with path.open("w", encoding="ascii") as stream:
            stream.write(f"{fps.VKD3D_HEADER}\n")
            for sequence, timestamp in zip(sequences, timestamps):
                stream.write(f"{sequence},{timestamp},1920,1080,{buffer_width},{buffer_height}\n")
        return path

    def metadata(self, name="metadata.json", *, trace=None, **settings):
        path = self.root / "present.csv" if trace is None else trace
        pid = settings.get("pid", 1234)
        metadata = {
            "schema_version": 1,
            "scene": "main-menu",
            "source": "vkd3d-present",
            "process": "FlightSimulator2024.exe",
            "api": "d3d12",
            "mode": "windowed-2d",
            "output_size": [1920, 1080],
            "render_size": [1920, 1080],
            "render_size_source": "UserCfg TAA fixed at 100% of native output",
            "frame_generation": False,
            "pid": 1234,
            "hardware_video": {"start": codec_snapshot(pid), "end": codec_snapshot(pid, frames=15, log_size=950)},
            "graphics_sha256": GRAPHICS,
            "timestamp_file_sha256": sha256(path.read_bytes()).hexdigest(),
            "start_ns": 0,
            "end_ns": fps.MIN_DURATION_NS,
        }
        metadata.update(settings)
        path = self.root / name
        path.write_text(json.dumps(metadata), encoding="utf-8")
        return path

    def test_full_native_run_and_insufficient_scene(self):
        path = self.trace(range(0, fps.MIN_DURATION_NS + 25 * MS + 1, 25 * MS))
        passed = fps.analyze(path, self.metadata())
        self.assertEqual(passed["verdict"], "pass")
        self.assertEqual(passed["metrics"]["slowest_25_percent_fps"], 40)
        self.assertEqual(passed["swapchain_buffer_sizes"], [(1920, 1080)])
        self.assertEqual(fps.analyze(path)["verdict"], "unverified")
        short = fps.analyze(path, self.metadata(end_ns=fps.MIN_DURATION_NS - 1))
        self.assertEqual(short["verdict"], "unverified")
        self.assertRegex(short["acceptance_issues"][0], "120 seconds")
        longer = fps.analyze(path, self.metadata(end_ns=fps.MIN_DURATION_NS + 1))
        self.assertEqual(longer["verdict"], "unverified")
        self.assertRegex(longer["acceptance_issues"][0], "exactly 120 seconds")

    def test_capture_uses_full_boundary_interval_and_retains_sequence_gap(self):
        timestamps = [0] + list(range(2000 * MS, fps.MIN_DURATION_NS + 300 * MS + 1, 25 * MS))
        path = self.trace(timestamps, sequences=[0] + list(range(2, len(timestamps) + 1)))
        metadata = self.metadata(start_ns=101 * MS, end_ns=fps.MIN_DURATION_NS + 101 * MS)
        report = fps.analyze(path, metadata)
        self.assertEqual(report["absent_sequences"], 1)
        self.assertEqual(report["first_present_ns"], 0)
        self.assertEqual(report["last_present_ns"], fps.MIN_DURATION_NS + 125 * MS)
        self.assertEqual(report["metrics"]["max_frame_time_ns"], 2000 * MS)
        self.assertEqual(report["scene_duration_ns"], fps.MIN_DURATION_NS)

    def test_reject_uncovered_scene_and_duplicate_metadata_keys(self):
        path = self.trace(range(0, fps.MIN_DURATION_NS, 25 * MS))
        metadata = self.metadata()
        with self.assertRaisesRegex(ValueError, "cover both scene boundaries"):
            fps.analyze(path, metadata)
        metadata.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate metadata field"):
            fps.analyze(path, metadata)

    def test_verify_source_resolution_and_no_frame_generation(self):
        path = self.trace(range(0, fps.MIN_DURATION_NS + 1, 25 * MS), buffer_size=(1280, 720))
        metadata = self.metadata(source="compositor", render_size=[1280, 720], frame_generation=True)
        report = fps.analyze(path, metadata)
        self.assertEqual(report["verdict"], "unverified")
        for field in ("source", "render_size", "frame_generation", "swap-chain buffers"):
            self.assertTrue(any(field in issue for issue in report["acceptance_issues"]))

    def test_capture_requires_recorded_graphics_source_log_digest_and_pid(self):
        path = self.trace(range(0, fps.MIN_DURATION_NS + 1, 25 * MS))
        report = fps.analyze(path, self.metadata(graphics_sha256=None, timestamp_file_sha256=None,
                                                 render_size_source=None, pid=True))
        self.assertEqual(report["verdict"], "unverified")
        for field in ("graphics_sha256", "timestamp_file_sha256", "render_size_source", " pid"):
            self.assertTrue(any(field in issue for issue in report["acceptance_issues"]))
        changed = fps.analyze(path, self.metadata(timestamp_file_sha256="b" * 64))
        self.assertEqual(changed["verdict"], "unverified")
        self.assertIn("timestamp file SHA-256 does not match the metadata", changed["acceptance_issues"])

    def test_capture_rejects_other_clock_and_compares_graphics_baseline(self):
        path = self.trace(range(0, fps.MIN_DURATION_NS + 1, 25 * MS))
        report = fps.analyze(path, self.metadata(timestamp_clock="android-uptime"))
        self.assertEqual(report["verdict"], "unverified")
        self.assertRegex(report["acceptance_issues"][0], "timestamp_clock")
        good = self.metadata(timestamp_clock=fps.VKD3D_CLOCK)
        self.assertEqual(fps.analyze(path, good, expected_graphics_sha256=GRAPHICS)["verdict"], "pass")
        changed = fps.analyze(path, good, expected_graphics_sha256="b" * 64)
        self.assertEqual(changed["verdict"], "unverified")
        self.assertIn("graphics SHA-256 does not match the expected baseline", changed["acceptance_issues"])

    def test_hardware_video_omission_or_damage_keeps_only_diagnostic_metrics(self):
        path = self.trace(range(0, fps.MIN_DURATION_NS + 1, 25 * MS))
        metadata = self.metadata()
        data = json.loads(metadata.read_text(encoding="utf-8"))
        del data["hardware_video"]
        metadata.write_text(json.dumps(data), encoding="utf-8")
        report = fps.analyze(path, metadata)
        self.assertEqual(report["verdict"], "unverified")
        self.assertEqual(report["metrics"]["slowest_25_percent_fps"], 40)
        self.assertRegex(report["acceptance_issues"][0], "hardware_video")

        valid = codec_snapshot()
        for evidence in (None, {"start": valid}, {"start": valid, "end": {"verified": True}},
                         {"start": valid, "end": codec_snapshot(ticks=5601)},
                         {"start": valid, "end": valid | {"hardware_frames_reported": 1}},
                         {"start": codec_snapshot(1235), "end": codec_snapshot(1235)}):
            with self.subTest(evidence=evidence):
                report = fps.analyze(path, self.metadata(hardware_video=evidence))
                self.assertEqual(report["verdict"], "unverified")
                self.assertEqual(report["metrics"]["slowest_25_percent_fps"], 40)
                self.assertTrue(report["acceptance_issues"])

    def test_suite_requires_hardware_evidence_in_every_scene_even_when_fps_misses_target(self):
        duration = fps.MIN_DURATION_NS
        path = self.trace(range(0, 2 * duration + 1, 40 * MS))
        menu = self.metadata()
        map_scene = self.metadata("map.json", scene="free-flight-map", start_ns=duration, end_ns=2 * duration,
                                  hardware_video=None)
        report = fps.suite({"main-menu": (path, menu), "free-flight-map": (path, map_scene)})
        self.assertEqual(report["verdict"], "unverified")
        self.assertEqual(report["scenes"]["main-menu"]["verdict"], "fail")
        self.assertEqual(report["scenes"]["free-flight-map"]["verdict"], "unverified")
        self.assertAlmostEqual(report["scenes"]["free-flight-map"]["metrics"]["slowest_25_percent_fps"], 25)

    def test_suite_requires_both_primary_scenes_and_shared_graphics(self):
        duration = fps.MIN_DURATION_NS
        path = self.trace(range(0, 2 * duration + 1, 25 * MS))
        menu = self.metadata()
        missing = fps.suite({"main-menu": (path, menu)})
        self.assertEqual(missing["verdict"], "unverified")
        self.assertIn("suite requires the free-flight-map scene", missing["acceptance_issues"])

        map_scene = self.metadata("map.json", scene="free-flight-map", start_ns=duration, end_ns=2 * duration,
                                  graphics_sha256="b" * 64)
        report = fps.suite({"main-menu": (path, menu), "free-flight-map": (path, map_scene)})
        self.assertEqual(report["verdict"], "unverified")
        self.assertIn("desktop graphics SHA-256 differs across scenes", report["acceptance_issues"])
        self.assertEqual(report["scenes"]["free-flight-map"]["verdict"], "pass")

    def test_suite_rejects_adjacent_metadata_windows_that_share_a_present_interval(self):
        duration = fps.MIN_DURATION_NS
        path = self.trace(range(0, 2 * duration + 27 * MS, 27 * MS))
        menu = self.metadata()
        map_scene = self.metadata("map.json", scene="free-flight-map", start_ns=duration, end_ns=2 * duration)
        report = fps.suite({"main-menu": (path, menu), "free-flight-map": (path, map_scene)})
        self.assertEqual(report["verdict"], "unverified")
        self.assertRegex(report["acceptance_issues"][0], "overlap in measured Present intervals")

    def test_suite_pass_fail_and_duplicate_capture(self):
        duration = fps.MIN_DURATION_NS
        path = self.trace(range(0, 2 * duration + 1, 25 * MS))
        menu = self.metadata()
        map_scene = self.metadata("map.json", scene="free-flight-map", start_ns=duration, end_ns=2 * duration)
        captures = {"main-menu": (path, menu), "free-flight-map": (path, map_scene)}
        suite = fps.suite(captures)
        self.assertEqual(suite["verdict"], "pass")
        self.assertEqual(suite["graphics_sha256"], GRAPHICS)

        output = StringIO()
        cockpit = self.trace(range(2 * duration, 3 * duration + 1, 40 * MS), name="cockpit.csv")
        c172 = self.metadata("c172.json", trace=cockpit, scene="c172-runway", aircraft="Cessna 172",
                             start_ns=2 * duration, end_ns=3 * duration)
        with redirect_stdout(output):
            code = fps.main(["suite", "--main-menu", str(path), str(menu), "--free-flight-map", str(path),
                             str(map_scene), "--c172-runway", str(cockpit), str(c172)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue())["scenes"]["c172-runway"]["verdict"], "fail")

        later_snapshot = self.trace(range(0, 2 * duration + 25 * MS + 1, 25 * MS), name="new.csv")
        map_scene = self.metadata("map.json", trace=later_snapshot, scene="free-flight-map", pid=1235,
                                  start_ns=MS, end_ns=duration + MS)
        captures["free-flight-map"] = (later_snapshot, map_scene)
        overlap = fps.suite(captures)
        self.assertEqual(overlap["verdict"], "unverified")
        self.assertRegex(overlap["acceptance_issues"][0], "overlap")

    def test_c172_evidence_requires_aircraft_and_capture_of_own_scene(self):
        path = self.trace(range(0, fps.MIN_DURATION_NS + 1, 25 * MS))
        settings = self.metadata(scene="c172-runway", aircraft="Cessna 152")
        report = fps.analyze(path, settings, scene="c172-runway")
        self.assertEqual(report["verdict"], "unverified")
        self.assertIn("metadata aircraft must be 'Cessna 172'", report["acceptance_issues"])

    def test_measure_cli_exits_cleanly_with_or_without_valid_capture(self):
        path = self.root / "timestamps.txt"
        path.write_text("0\n20000000\n", encoding="ascii")
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(fps.main(["measure", str(path)]), 0)
        self.assertEqual(json.loads(output.getvalue())["metrics"]["average_fps"], 50)

        path.write_text("0\n0\n", encoding="ascii")
        errors = StringIO()
        with redirect_stderr(errors):
            self.assertEqual(fps.main(["measure", str(path)]), 2)
        self.assertIn("strictly increase", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
