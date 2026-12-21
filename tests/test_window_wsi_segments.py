from contextlib import redirect_stderr, redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import window_idle as idle, window_wsi as wsi, window_wsi_segments as segments


S = segments.SECOND
MS = segments.MILLISECOND


def lane(role, count, *, offset=0, requests=None, times_ms=None, partial=False):
    next_request = 1
    rows = []
    for i in range(count):
        n = requests[i] if requests else 10
        cost = (times_ms[i] if times_ms else 2) * MS
        row = dict.fromkeys(wsi.COLUMNS, 0)
        row.update(role=role, start_ns=offset + i * S, end_ns=offset + (i + 1) * S,
                   partial=int(partial and i == count - 1), first_request=next_request,
                   last_request=next_request + n - 1, requests=n, sync0=n,
                   total_calls=n, total_ns=n * cost, total_max_ns=cost)
        if role == "queue":
            row.update(successful_present=n - 1, mailbox=n - 1, queue_present_calls=n,
                       queue_present_ns=n * MS, queue_present_max_ns=MS)
        rows.append(row)
        next_request += n
    return rows


def csv_text(rows):
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=wsi.COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def parse(rows):
    return list(wsi.read(StringIO(csv_text(rows))))


def observation(seconds, age, *, focused=True):
    return idle.Observation(int(seconds * S), True, focused, False, age)


class WindowWsiSegmentsTest(unittest.TestCase):
    def test_manual_split_weights_work_and_keeps_role_coverage_separate(self):
        rows = parse(lane("app", 6, requests=[2, 2, 8, 4, 4, 4],
                          times_ms=[1, 2, 6, 8, 3, 9], partial=True)
                     + lane("queue", 6, offset=S // 4, partial=True))
        report = segments.analyze(rows, [segments.Window("menu", S // 4, 6 * S)], splits=[7 * S // 2])
        result = report["windows"][0]["comparisons"][0]
        app, queue, waiter = (result["roles"][role] for role in wsi.ROLES)
        self.assertEqual(app["before"]["included_ns"], [S, 3 * S])
        self.assertEqual(app["before"]["covered_ns"], 2 * S)
        self.assertEqual(app["before"]["uncovered_ns"], 5 * S // 4)
        self.assertEqual(app["before"]["requests_per_second"], 5)
        self.assertEqual(app["before"]["sites"]["total"]["ms_per_request"], 5.2)
        self.assertEqual(app["before"]["sites"]["total"]["calls_per_second"], 5)
        self.assertEqual(app["after"]["requests_per_second"], 4)
        self.assertAlmostEqual(app["after_minus_before"]["sites"]["total"]["ms_per_request"], -2.2)
        self.assertEqual([bucket["reason"] for bucket in app["after"]["discarded_buckets"]],
                         ["outside-boundary", "partial"])
        self.assertEqual(queue["before"]["covered_ns"], 3 * S)
        self.assertEqual(queue["before"]["successful_present_per_second"], 9)
        self.assertEqual(queue["after_minus_before"]["successful_present_per_second"], 0)
        self.assertIsNone(waiter["after_minus_before"])
        self.assertEqual(result["boundary_uncertainty_ns"], 0)

    def test_idle_threshold_has_a_conservative_bracket_and_stops_at_reset(self):
        rows = parse(lane("app", 20) + lane("queue", 20, offset=400 * MS))
        samples = [observation(i, 50_000 + i * 1000) for i in range(5, 15)]
        samples += [observation(15, 500), observation(16, 1500)]
        report = segments.analyze(rows, [segments.Window("map", 0, 18 * S)], observations=samples, age_ms=60_000)
        result = report["windows"][0]["comparisons"][0]
        self.assertEqual(result["boundary_uncertainty_ns"], S)
        self.assertEqual(result["requested_before_ns"], [5 * S, 9 * S])
        self.assertEqual(result["requested_after_ns"], [10 * S, 14 * S])
        self.assertEqual(result["boundary"]["before_observation"]["last_input_age_ms"], 59_000)
        self.assertEqual(result["boundary"]["after_observation"]["last_input_age_ms"], 60_000)
        app = result["roles"]["app"]
        self.assertEqual(app["before"]["included_ns"], [5 * S, 9 * S])
        self.assertEqual(app["after"]["included_ns"], [10 * S, 14 * S])
        self.assertEqual(app["buckets_intersecting_uncertain_interval"],
                         [{"start_ns": 9 * S, "end_ns": 10 * S, "requests_in_bucket": 10}])
        queue = result["roles"]["queue"]
        self.assertEqual(queue["after"]["included_ns"], [10 * S + 400 * MS, 13 * S + 400 * MS])

    def test_threshold_across_loss_of_focus_or_gap_is_not_counted(self):
        window = segments.Window("menu", 0, 8 * S)
        cases = (
            [observation(1, 59_000), observation(2, 60_000, focused=False), observation(3, 61_000)],
            [observation(1, 59_000), observation(3, 61_000)],
            [observation(1, 61_000), observation(2, 62_000)],
        )
        for samples in cases:
            with self.subTest(samples=samples):
                self.assertEqual(segments.idle_boundaries(samples, window, 60_000, 1500 * MS), [])

    def test_idle_drop_modes_do_not_treat_tick_wrap_as_an_input(self):
        window = segments.Window("menu", 0, 8 * S)
        samples = [observation(1, idle.UINT32_MAX - 900), observation(2, 100),
                   observation(3, 1100), observation(4, 25), observation(5, 1025)]
        boundaries = segments.idle_boundaries(samples, window, None, 1500 * MS)
        self.assertEqual(len(boundaries), 1)
        self.assertEqual(boundaries[0]["kind"], "input-age-drop")
        self.assertEqual((boundaries[0]["earliest_ns"], boundaries[0]["latest_ns"]), (3 * S, 4 * S))

    def test_cli_batches_explicit_scenes_with_independent_manual_splits(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "window-wsi.csv"
            path.write_text(csv_text(lane("app", 10) + lane("queue", 10)))
            args = [str(path)]
            for label, start, end in (("main-menu", 0, 4), ("free-flight-map", 4, 10)):
                scene = root / f"{label}.json"
                scene.write_text(json.dumps({"schema_version": 1, "scene": label,
                                             "start_ns": start * S, "end_ns": end * S}))
                args += ["--scene-json", str(scene)]
            args += ["--split-ns", str(2 * S), "--split-ns", str(7 * S), "--before-s", "1", "--after-s", "2"]
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(segments.main(args), 0)
            result = json.loads(output.getvalue())
            menu, flight_map = result["windows"]
            self.assertEqual(menu["window"]["label"], "main-menu")
            self.assertEqual(menu["comparisons"][0]["requested_before_ns"], [S, 2 * S])
            self.assertEqual(flight_map["window"]["label"], "free-flight-map")
            self.assertEqual(flight_map["comparisons"][0]["requested_after_ns"], [7 * S, 9 * S])

    def test_cli_reads_idle_age_and_rejects_an_unterminated_wsi_row(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            path, probe = root / "window-wsi.csv", root / "idle-window.csv"
            text = csv_text(lane("queue", 6))
            path.write_text(text)
            probe.write_text(idle.IDLE_HEADER + "\n" + "".join(
                f"{i * S},1,1,0,{57_000 + i * 1000}\n" for i in range(7)))
            args = [str(path), "--idle", str(probe), "--age-ms", "60000"]
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(segments.main(args), 0)
            result = json.loads(output.getvalue())
            self.assertEqual(result["idle_selection"]["age_ms"], 60_000)
            self.assertEqual(result["windows"][0]["comparisons"][0]["requested_after_ns"], [3 * S, 6 * S])
            path.write_text(text.rstrip("\r\n"))
            with redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit) as exit_status:
                segments.main(args)
            self.assertEqual(exit_status.exception.code, 2)
            self.assertIn("Unterminated WSI row", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
