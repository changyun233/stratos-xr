import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import foc_timing as timing


class DeviceTimingTest(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        elapsed = {"jit": 80, "disk": 75, "offline": 77, "main": 70}
        rows = [{mode: (elapsed[mode] + index) * 1_000_000 for mode in order}
                for index, order in enumerate(timing._MAIN_ORDERS)]
        scores = timing.summarize(rows, main=True)
        scores["post"] = {
            "disk": {"jit": 0, "disk_installed": 257, "offline_installed": 0},
            "offline": {"jit": 0, "disk_installed": 0, "offline_installed": 266},
            "main": {"jit": 0, "disk_installed": 0, "offline_installed": 266, "codemap_unchanged": True},
        }
        self.report = {"sample": "wide", "wide": True, "version": "a" * 40, "main_replay_supported": True,
                       "cache": {"blocks": 257, "entries": 266}, "stages": {"jit": {"jit": 257}}, "timing": scores}
        self.report["sha256"] = {key: "1" * 64 for key in
                                 ("libarm64ecfex.dll", "FEXOfflineCompiler64.exe", "original", "changed")}
        entries = [(mode, 999_000_000) for mode in elapsed]
        entries.extend((mode, ns) for row in rows for mode, ns in row.items())
        digests = {name: "0" * 64 for name in ("system.reg", "user.reg", "userdef.reg")}
        self.status = {"failure": None, "registry_before": digests, "registry_after": dict(digests),
                       "wine_stopped": True, "cleanup": True, "timing_cpu": [
            {"sample": index, "mode": mode, "elapsed_ns": ns, "user_ns": ns // 2, "system_ns": ns // 4}
            for index, (mode, ns) in enumerate(entries, 1)
        ]}
        phases = ["preflight"] + ["before-timed-probe", "after-timed-probe"] * len(entries)
        self.thermal = {"thermal": [
            {"phase": phase, "sample": {"status": "0", "wakefulness": "Awake",
                                        "cpu5_cap_kHz": "1900800", "cpu6_cap_kHz": "1497600"}}
            for phase in phases
        ]}

    def write(self, directory=None):
        directory = self.root if directory is None else directory
        for name, data in (("report", self.report), ("status", self.status), ("thermal", self.thermal)):
            (directory / f"{name}.json").write_text(json.dumps(data))

    def test_complete_device_timing_excludes_warmups_and_matches_paired_scores(self):
        self.write()
        scores = timing.summarize_device(self.root)
        self.assertEqual(scores["scored_rounds"], 12)
        self.assertEqual(scores["warmups_excluded"], 4)
        self.assertEqual(scores["thermal_observations"], 105)
        self.assertEqual(scores["modes"]["main"]["samples"], 12)
        self.assertEqual(scores["modes"]["main"]["wall_median_ms"], 75.5)
        self.assertEqual(scores["modes"]["main"]["wall_quartiles_ms"], [72.75, 78.25])
        self.assertEqual(scores["modes"]["main"]["cpu_median_ms"], 56.625)
        self.assertNotIn("peak_rss_median_kib", scores["modes"]["main"])
        self.assertEqual(scores["main_vs"]["disk"]["wins"], 12)
        self.assertEqual(scores["main_vs"]["disk"]["median_ms_saved"], 5)
        self.assertEqual(scores["main_vs"]["disk"]["paired_ms_saved_quartiles"], [5, 5])

    def test_wait4_memory_requires_complete_batches_and_excludes_warmups(self):
        self.status["timing_clock_sha256"] = "d" * 64
        self.write()
        with self.assertRaisesRegex(ValueError, "timer identity or memory accounting"):
            timing.summarize_device(self.root)
        for index, sample in enumerate(self.status["timing_cpu"]):
            sample.update(max_rss_kib=900_000 if index < 4 else 30_000, minor_faults=400, major_faults=2)
        self.write()
        stats = timing.summarize_device(self.root)["modes"]["main"]
        self.assertEqual(stats["peak_rss_median_kib"], 30_000)
        self.assertEqual(stats["peak_rss_max_kib"], 30_000)
        self.assertEqual(stats["minor_faults_median"], 400)
        self.assertEqual(stats["major_faults_median"], 2)
        self.status["timing_cpu"][-1].pop("major_faults")
        self.write()
        with self.assertRaisesRegex(ValueError, "incomplete memory"):
            timing.summarize_device(self.root)

    def test_aborted_run_never_prints_scored_output(self):
        self.status["failure"] = "temperature changed during timing"
        self.write()
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(timing.main([str(self.root)]), 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("rejected", stderr.getvalue())

    def test_missing_samples_unfinished_report_or_post_readonly_evidence_fails(self):
        self.status["timing_cpu"].pop()
        self.write()
        with self.assertRaisesRegex(ValueError, "48 scored"):
            timing.summarize_device(self.root)
        self.report.pop("timing")
        self.write()
        with self.assertRaisesRegex(ValueError, "twelve completed"):
            timing.summarize_device(self.root)

    def test_sample_mode_time_and_order_are_checked(self):
        sample = self.status["timing_cpu"][4]
        for key, invalid in (("mode", "main"), ("elapsed_ns", 99), ("sample", 6), ("system_ns", -1)):
            previous, sample[key] = sample[key], invalid
            with self.subTest(field=key):
                self.write()
                with self.assertRaisesRegex(ValueError, "device sample 5"):
                    timing.summarize_device(self.root)
            sample[key] = previous
        self.report["timing"]["runs_ns"][0].reverse()
        self.write()
        with self.assertRaisesRegex(ValueError, "out of sequence"):
            timing.summarize_device(self.root)

    def test_registry_wake_thermal_caps_and_readout_pairing_are_checked(self):
        self.status["registry_after"]["user.reg"] = "1" * 64
        self.write()
        with self.assertRaisesRegex(ValueError, "registry"):
            timing.summarize_device(self.root)
        self.status["registry_after"] = self.status["registry_before"]
        snapshot = self.thermal["thermal"][-1]["sample"]
        for key, invalid in (("status", "1"), ("wakefulness", "Asleep"), ("cpu6_cap_kHz", "1209600")):
            previous, snapshot[key] = snapshot[key], invalid
            with self.subTest(field=key):
                self.write()
                with self.assertRaisesRegex(ValueError, "CPU caps changed"):
                    timing.summarize_device(self.root)
            snapshot[key] = previous
        self.thermal["thermal"].pop()
        self.write()
        with self.assertRaisesRegex(ValueError, "paired device thermal"):
            timing.summarize_device(self.root)

    def test_merge_scores_24_original_pairs_and_rejects_reused_data(self):
        self.write()
        second = self.root / "second"
        second.mkdir()
        self.write(second)
        with self.assertRaisesRegex(ValueError, "distinct"):
            timing.merge_device_runs(self.root, self.root.resolve())
        with self.assertRaisesRegex(ValueError, "repeated pairs"):
            timing.merge_device_runs(self.root, second)

        offset = {"main": 1_000_000, "disk": 2_000_000, "offline": 3_000_000, "jit": 4_000_000}
        self.report["timing"]["runs_ns"] = [
            [(mode, ns + offset[mode]) for mode, ns in row] for row in self.report["timing"]["runs_ns"]
        ]
        adjusted = [item for row in self.report["timing"]["runs_ns"] for item in row]
        for record, sample in zip(adjusted, self.status["timing_cpu"][4:], strict=True):
            sample["elapsed_ns"] = record[1]
        self.write(second)
        pooled = timing.merge_device_runs(self.root, second)
        self.assertEqual(pooled["paired_rounds"], 24)
        self.assertEqual(pooled["comparisons"]["main_vs_disk"], {
            "median_ms_saved": 5.5, "paired_ms_saved_quartiles": [5.0, 6.0],
            "wins": 24, "ties": 0, "losses": 0,
        })

        self.report["sha256"]["original"] = "2" * 64
        self.write(second)
        with self.assertRaisesRegex(ValueError, "checksums"):
            timing.merge_device_runs(self.root, second)
        self.report["sha256"]["original"] = "1" * 64
        for point in self.thermal["thermal"]:
            point["sample"]["cpu6_cap_kHz"] = "1209600"
        self.write(second)
        with self.assertRaisesRegex(ValueError, "thermal caps"):
            timing.merge_device_runs(self.root, second)


if __name__ == "__main__":
    unittest.main()
