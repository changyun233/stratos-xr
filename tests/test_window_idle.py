from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import window_fps as fps, window_idle as idle


S = idle.SECOND
MS = idle.MILLISECOND


def presents(stamps, missing_after=None):
    return [fps.Present(stamp, index + 1 + (missing_after is not None and index >= missing_after),
                        fps.TARGET_SIZE, fps.TARGET_SIZE)
            for index, stamp in enumerate(stamps)]


def make_observations(stamps):
    return [idle.Observation(stamp, True, True, False, stamp // MS + 10) for stamp in stamps]


class WindowIdleTest(unittest.TestCase):
    def test_aligns_edges_and_keeps_a_whole_stall_once(self):
        frames = presents([0, S // 2, S, 3 * S + 100 * MS, 4 * S], missing_after=3)
        report = idle.diagnose(frames, None, S, 4 * S)
        first, empty, recovery = report["seconds"]
        self.assertEqual(first["present"]["intervals_ns"], [500 * MS])
        self.assertEqual(empty["present"]["intervals_ns"], [])
        self.assertIsNone(empty["present"]["median_interval_ns"])
        self.assertEqual(empty["present"]["coverage"], "bracketed")
        self.assertEqual(recovery["present"]["intervals_ns"], [2 * S + 100 * MS])
        self.assertEqual(recovery["present"]["sequence_gaps"], 1)
        self.assertEqual(first["idle"]["coverage"], "not-provided")
        self.assertIsNone(report["first_cadence_95_to_105_ms_for_10_seconds"])

    def test_finds_first_ten_full_consecutive_qualifying_seconds(self):
        frames = presents([*range(0, 2 * S + 1, 80 * MS), *range(2 * S + 100 * MS, 14 * S + 1, 100 * MS)])
        observations = make_observations(range(0, 15 * S, S))
        report = idle.diagnose(frames, observations, 0, 14 * S)
        candidate = report["first_cadence_95_to_105_ms_for_10_seconds"]
        self.assertEqual((candidate["start_ns"], candidate["end_ns"]), (2 * S, 12 * S))
        self.assertEqual(candidate["first_qualifying_bucket_ns"], [2 * S, 3 * S])
        self.assertEqual(candidate["previous_bucket_median_ns"], 80 * MS)
        self.assertFalse(candidate["left_censored"])
        self.assertEqual(candidate["idle"]["coverage"], "bracketed")
        self.assertEqual(candidate["idle"]["at_or_before_start"]["last_input_age_ms"], 2010)
        self.assertEqual(candidate["idle"]["at_or_after_end"]["last_input_age_ms"], 12010)
        report = idle.diagnose(frames, observations, 0, 12 * S - 1)
        self.assertIsNone(report["first_cadence_95_to_105_ms_for_10_seconds"])

    def test_nearby_ranges_with_incomplete_present_boundaries_cannot_enter_candidate(self):
        start = 8 * S
        frames = presents(range(start + 100 * MS, start + 12 * S + 1, 100 * MS))
        report = idle.diagnose(frames, None, start, start + 12 * S)
        self.assertEqual(report["seconds"][0]["present"]["coverage"], "unbracketed")
        result = report["first_cadence_95_to_105_ms_for_10_seconds"]
        self.assertEqual((result["start_ns"], result["end_ns"]), (start + S, start + 11 * S))
        self.assertTrue(result["left_censored"])

    def test_idle_gap_and_loss_of_focus_are_kept_as_observations(self):
        base = 8001 * S + 123_456_789
        frames = presents(range(base, base + 5 * S + 1, 100 * MS))
        observations = [idle.Observation(base - 100 * MS, True, True, False, 450),
                        idle.Observation(base + 925 * MS, True, True, False, 1475),
                        idle.Observation(base + 3 * S, False, True, True, None),
                        idle.Observation(base + 4 * S, True, False, False, 6)]
        seconds = idle.diagnose(frames, observations, base, base + 5 * S)["seconds"]
        self.assertEqual(seconds[0]["idle"]["coverage"], "spacing-gap")
        self.assertEqual(seconds[0]["idle"]["observations"][0]["last_input_age_ms"], 1475)
        self.assertEqual(seconds[0]["idle"]["observation_gaps_ns"], [(base + 925 * MS, base + 3 * S)])
        self.assertEqual(seconds[1]["idle"]["observations"], [])
        self.assertEqual(seconds[3]["idle"]["bracketing_state_values"]["thread_focus"], [False, True])
        self.assertIsNone(seconds[3]["idle"]["observations"][0]["last_input_age_ms"])
        self.assertEqual(seconds[-1]["idle"]["coverage"], "unbracketed")
        self.assertEqual(seconds[-1]["idle"]["observations"][0]["last_input_age_ms"], 6)

    def test_empty_idle_log_and_nonoverlap_are_distinct(self):
        frames = presents(range(0, 12 * S + 1, 100 * MS))
        blank = idle.read_idle(StringIO(idle.IDLE_HEADER + "\n"))
        report = idle.diagnose(frames, blank, 0, 12 * S)
        self.assertEqual(report["seconds"][0]["idle"]["coverage"], "unbracketed")
        self.assertTrue(report["first_cadence_95_to_105_ms_for_10_seconds"]["left_censored"])
        with self.assertRaisesRegex(ValueError, "do not overlap"):
            idle.select_bounds(frames, make_observations([13 * S, 14 * S]), None, None, None)

    def test_reader_accepts_unsigned_wrap_value_and_rejects_bad_rows(self):
        header = idle.IDLE_HEADER + "\n"
        parsed = idle.read_idle(StringIO(header + "10,1,1,0,4294967295\n11,0,1,1,\n12,1,0,0,0\n"))
        self.assertEqual([s.last_input_age_ms for s in parsed], [4294967295, None, 0])
        failures = ("10,1,0,0,\n", "10,0,0,0,10\n", "10,1,0,0,4294967296\n",
                    "10,2,0,0,\n", "10,1,1,0,10", "10,0,1,0,\n10,0,1,0,\n")
        for bad in failures:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                idle.read_idle(StringIO(header + bad))

    def test_present_size_and_cadence_boundaries(self):
        frames = presents(range(0, 12 * S + 1, 100 * MS))
        frames[20] = fps.Present(2 * S, 21, (1280, 720), fps.TARGET_SIZE)
        with self.assertRaisesRegex(ValueError, "1920x1080"):
            idle.diagnose(frames, None, 0, 12 * S)
        with self.assertRaisesRegex(ValueError, "timestamp units"):
            idle.diagnose(frames, None, 0, idle.MAX_WINDOW_NS + 1)
        for value, expected in ((95 * MS - 1, False), (95 * MS, True),
                                (105 * MS, True), (105 * MS + 1, False)):
            bucket = {"start_ns": 10, "end_ns": 10 + S,
                      "present": {"coverage": "bracketed", "median_interval_ns": value}}
            self.assertEqual(idle.qualifies(bucket), expected)

    def test_cli_uses_filename_wine_pid_and_records_exit_without_claiming_acceptance(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            trace = root / "window-present-1328-1-18100869.csv"
            probe = root / "idle-window-0.csv"
            scene = root / "scene.json"
            trace.write_text(fps.VKD3D_HEADER + "\n" + "".join(
                f"{index + 1},{stamp},1920,1080,1920,1080\n"
                for index, stamp in enumerate(range(0, 11 * S + 1, 100 * MS))))
            probe.write_text(idle.IDLE_HEADER + "\n" + "".join(
                f"{stamp},1,1,0,{stamp // MS}\n" for stamp in range(0, 12 * S, S)))
            scene.write_text(json.dumps({"schema_version": 1, "start_ns": S, "end_ns": 11 * S,
                                         "timestamp_file_sha256": "1" * 64}))
            args = [str(trace), str(probe), "--scene-json", str(scene), "--idle-exit-code", "4"]
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(idle.main(args + ["--wine-pid", "1328"]), 0)
            report = json.loads(output.getvalue())
            self.assertEqual(report["idle_probe"]["present_filename_wine_pid"], 1328)
            self.assertFalse(report["idle_probe"]["capture_context_supplied"])
            self.assertEqual(report["idle_probe"]["exit_code"], 4)
            self.assertEqual(report["start_ns"], S)
            self.assertIn("timestamp file SHA-256 does not match scene metadata", report["scene_evidence"]["issues"])
            self.assertNotIn("verdict", report)
            with redirect_stderr(StringIO()) as why:
                self.assertEqual(idle.main(args + ["--wine-pid", "20542"]), 2)
            self.assertIn("does not match", why.getvalue())


if __name__ == "__main__":
    unittest.main()
