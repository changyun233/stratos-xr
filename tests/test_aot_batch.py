import json
from pathlib import Path
import tempfile
import unittest

from scripts import aot_batch


def batch_output(trial, *, timings=(12, 10, 11, 8, 6, 7)):
    lines = ["evshim: initialized"]
    mixes = ((95, 75, 50, 10), (75, 50, 10, 95), (50, 10, 95, 75))[trial - 1]
    sizes = (0, 0, 1, 4, 16, 64)
    for mix in mixes:
        for round_number in range(1, 7):
            modes = list(range(6))
            rotation = (round_number + trial - 1) % 6
            for mode in modes[rotation:] + modes[:rotation]:
                ns = timings[mode] + round_number - 3.5
                lines.append(
                    f"mix={mix} round={round_number} mode={mode} batch={sizes[mode]} ns={ns:.2f}"
                )
    return "\n".join(lines) + "\n"


def status_record():
    names = ("check", "bench-1", "bench-2", "bench-3")
    phases = ["preflight"]
    for name in names:
        phases.extend((f"before-{name}", f"after-{name}"))
    return {
        "thermal_ok": True,
        "thermal": [
            {
                "phase": phase,
                "sample": {
                    "status": "0",
                    "cpu5_cap_kHz": "1800000",
                    "cpu6_cap_kHz": "2200000",
                    "uptime_s": str(123 + index),
                },
            }
            for index, phase in enumerate(phases)
        ],
        "wine_idle": True,
        "cleanup": True,
        "programs": [{"name": name, "exit_code": 0, "adb_exit_code": 0} for name in names],
    }


class BatchAnalysisTest(unittest.TestCase):
    def test_parser_rotations_and_times(self):
        for trial in (1, 2, 3):
            with self.subTest(trial=trial):
                results = aot_batch.parse(batch_output(trial), trial)
                self.assertEqual(set(results), {95, 75, 50, 10})
                self.assertEqual(results[95], (12, 10, 11, 8, 6, 7))

    def test_parser_rejects_incomplete_wrong_trial_and_invalid_rows(self):
        original = batch_output(1)
        lines = original.splitlines()
        swapped = lines.copy()
        swapped[1], swapped[2] = swapped[2], swapped[1]
        invalid = {
            "missing": (original.rsplit("\n", 2)[0], 1),
            "extra": (original + lines[-1], 1),
            "swapped": ("\n".join(swapped), 1),
            "wrong trial": (original, 2),
            "wrong batch": (original.replace("mode=2 batch=1", "mode=2 batch=4", 1), 1),
            "zero time": (original.replace("ns=7.50", "ns=0.00", 1), 1),
            "non-numeric time": (original.replace("ns=7.50", "ns=nan", 1), 1),
        }
        for name, (text, trial) in invalid.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                aot_batch.parse(text, trial)

    def test_packed_mode_requires_marker_before_measurements_in_each_trial(self):
        for trial in (1, 2, 3):
            original = batch_output(trial)
            marker = "batch_input=pack_in_timed_region\n"
            packed = "evshim: initialized\n" + marker + original
            self.assertEqual(aot_batch.parse(packed, trial, packed=True), aot_batch.parse(original, trial))
            with self.assertRaises(ValueError):
                aot_batch.parse(packed, trial)
            with self.assertRaisesRegex(ValueError, "expected timed descriptor packing"):
                aot_batch.parse(original + marker, trial, packed=True)
            with self.assertRaises(ValueError):
                aot_batch.parse(marker + packed, trial, packed=True)

    def test_analyze_uses_paired_process_baselines_and_strict_wins(self):
        timings = [
            (20, 5, 10, 5, 7, 8),
            (5, 20, 10, 4, 7, 8),
            (20, 40, 10, 8, 7, 8),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "status.json").write_text(json.dumps(status_record()))
            (path / "check.stdout").write_text("Matched 1024 x86-64 reference cases through ARM64EC DLL")
            for trial, sample in enumerate(timings, 1):
                (path / f"bench-{trial}.stdout").write_text(batch_output(trial, timings=sample))
            report = aot_batch.analyze(path)
            self.assertEqual(report["trials"], 3)
            self.assertEqual(report["rounds_per_trial"], 6)
            row = report["measurements"][0]
            self.assertEqual(row["target_short_pct"], 95)
            self.assertEqual(len(row["modes"]), 6)
            mode = row["modes"]["batch_4"]
            self.assertEqual(mode["trial_median_ns_per_item"], [5, 4, 8])
            self.assertEqual(mode["median_ns_per_item"], 5)
            self.assertEqual(mode["comparisons"]["x64"], {"median_speedup": 2.5, "process_wins": 3})
            self.assertEqual(mode["comparisons"]["arm64ec"], {"median_speedup": 5, "process_wins": 2})
            self.assertEqual(mode["comparisons"]["fastest_single"],
                             {"median_speedup": 1.25, "process_wins": 2})
            status = status_record()
            status["programs"][-1]["exit_code"] = 1
            (path / "status.json").write_text(json.dumps(status))
            with self.assertRaisesRegex(ValueError, "Incomplete program"):
                aot_batch.analyze(path)

    def test_thermal_requires_valid_complete_samples(self):
        aot_batch.verify_thermal(status_record())
        for reason in ("missing flag", "false flag", "missing sample", "phase", "status", "cap", "uptime"):
            status = status_record()
            if reason == "missing flag":
                del status["thermal_ok"]
            elif reason == "false flag":
                status["thermal_ok"] = False
            elif reason == "missing sample":
                status["thermal"].pop()
            elif reason == "phase":
                status["thermal"][-1]["phase"] = "before-bench-3"
            else:
                key, value = {
                    "status": ("status", "2"),
                    "cap": ("cpu5_cap_kHz", "900000"),
                    "uptime": ("uptime_s", "1"),
                }[reason]
                status["thermal"][-1]["sample"][key] = value
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                aot_batch.verify_thermal(status)


if __name__ == "__main__":
    unittest.main()
