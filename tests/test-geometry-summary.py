import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


TOOL = Path(__file__).resolve().parents[1] / "tools/probes/geometry-summary.py"
HEADER = "phase,batch,passes,ticks,ticks_per_second,covered,position_sum"


class GeometrySummaryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def process(self, name, first, hot, passes=4):
        path = self.root / name
        lines = [HEADER, f"first-call,0,1,{first},1000000,12927,8092872"]
        for index, time in enumerate(hot, 1):
            lines.append(f"hot,{index},{passes},{time * passes},1000000,{12927 * passes},{8092872 * passes}")
        path.write_text("\n".join(lines) + "\n", encoding="ascii")
        return str(path)

    def run_tool(self, *args):
        return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, timeout=10)

    def test_group_medians_use_each_process_once(self):
        generic = [self.process(f"generic-{i}.csv", 90 + i * 10, [10 + i * 2, 11 + i * 2, 1000]) for i in range(3)]
        oryon = [self.process(f"oryon-{i}.csv", 70 + i * 10, [5 + i, 6 + i, 200]) for i in range(3)]
        result = self.run_tool("--short-test", "--group", "generic", *generic, "--group", "oryon", *oryon)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["short_test"])
        self.assertEqual(report["hot_batches_per_process"], 3)
        self.assertEqual(report["passes_per_hot_batch"], 4)
        baseline, candidate = (report["groups"][name] for name in ("generic", "oryon"))
        self.assertEqual(baseline["process_count"], 3)
        self.assertEqual(baseline["first_call_median_us"], 100)
        self.assertEqual(baseline["hot_median_us_per_pass"], 13)
        self.assertEqual(candidate["first_call_ratio_to_baseline"], 0.8)
        self.assertAlmostEqual(candidate["hot_ratio_to_baseline"], 7 / 13)

    def test_can_select_baseline_and_normalize_process_frequencies(self):
        generic = self.process("generic.csv", 100, [40, 48])
        oryon = self.process("oryon.csv", 100, [40, 48])
        path = Path(oryon)
        path.write_text(path.read_text(encoding="ascii").replace("1000000", "2000000"), encoding="ascii")
        result = self.run_tool("--baseline", "oryon", "--group", "generic", generic, "--group", "oryon", oryon)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["baseline"], "oryon")
        self.assertEqual(report["groups"]["generic"]["hot_ratio_to_baseline"], 2)
        self.assertEqual(report["groups"]["generic"]["first_call_ratio_to_baseline"], 2)

    def test_reject_duplicate_process_even_with_different_line_endings(self):
        generic = self.process("generic.csv", 100, [12])
        copied = self.root / "copied.csv"
        copied.write_bytes(Path(generic).read_bytes().replace(b"\n", b"\r\n"))
        result = self.run_tool("--group", "generic", generic, "--group", "oryon", str(copied))
        self.assertEqual(result.returncode, 2)
        self.assertIn("repeated process CSV", result.stderr)

    def test_reject_mismatched_workload_and_unverified_result(self):
        generic = self.process("generic.csv", 100, [12], passes=4)
        oryon = self.process("oryon.csv", 92, [10], passes=8)
        args = ["--group", "generic", generic, "--group", "oryon", oryon]
        result = self.run_tool(*args)
        self.assertEqual(result.returncode, 2)
        self.assertIn("same number of hot batches and passes", result.stderr)
        path = Path(oryon)
        path.write_text(path.read_text(encoding="ascii").replace("12927", "12928"), encoding="ascii")
        result = self.run_tool(*args)
        self.assertEqual(result.returncode, 2)
        self.assertIn("coverage differs", result.stderr)


if __name__ == "__main__":
    unittest.main()
