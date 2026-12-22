"""Validate stdout handling with synthetic parser fixtures. No GPU timings are measured here."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import turnip_draw as draw


class TestDrawCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.oracle = draw.load_oracle()

    def capture(self, mode="both"):
        lines = [f"probe=v1 mode={mode} rounds=1 frames=2 warmup=1",
                 "adapter=Adreno vendor=5143 device=0a31", "d3d12_render_pass_tier=0"]
        for name in (("low", "high") if mode == "both" else (mode,)):
            lines += [draw.WORKLOAD[name], f"round workload={name} round=0 frames=2 gpu_mean_ms=1.1000 "
                      f"gpu_p50_ms=1.0000 gpu_p95_ms=1.2000 submit_wait_mean_ms=1.5000 "
                      f"pixels=2073600 digest={self.oracle[name, 0]}"]
        return "\r\n".join([*lines, "PASS", ""])

    def test_valid(self):
        for mode in ("low", "high", "both"):
            with self.subTest(mode=mode):
                result = draw.parse(self.capture(mode), self.oracle)
                self.assertEqual(list(result.rows), ["low", "high"] if mode == "both" else [mode])
                self.assertTrue(all(rows[0].gpu == 1.1 for rows in result.rows.values()))

    def test_incomplete_or_inconsistent(self):
        text = self.capture()
        for before, after in (("PASS", ""), ("PASS", "PASS\r\nPASS"), ("PASS", "PASS\r\ngarbage"),
                              ("mode=both", "mode=low"), ("rounds=1", "rounds=2"), ("frames=2", "frames=257"),
                              ("gpu_mean_ms=1.1000", "gpu_mean_ms=1.1000 gpu_mean_ms=1.1000"),
                              ("warmup=1", "warmup=0"), ("adapter=Adreno", "adapter=Other"),
                              ("tier=0", "tier=3"), ("draws=12", "draws=11"),
                              ("round=0", "round=1"), ("round=0 frames=2", "round=0 frames=1"),
                              ("covered_pixels=2073600", "covered_pixels=2073599"),
                              (" pixels=2073600", " pixels=1"), ("9009b8e251020825", "0000000000000000"),
                              ("p95_ms=1.2000", "p95_ms=0.9000"), ("p50_ms=1.0000", "p50_ms=nan"),
                              ("wait_mean_ms=1.5000", "wait_mean_ms=0.0000")):
            with self.subTest(change=(before, after)), self.assertRaises(ValueError):
                draw.parse(text.replace(before, after, 1), self.oracle)

    def test_pairs(self):
        text = self.capture()
        baseline = draw.parse(text, self.oracle)
        for before, after in (("warmup=1", "warmup=2"), ("tier=0", "tier=1"),
                              ("vendor=5143", "vendor=1111"), ("device=0a31", "device=0a32")):
            with self.subTest(change=(before, after)), self.assertRaises(ValueError):
                draw.comparable(baseline, draw.parse(text.replace(before, after), self.oracle))


if __name__ == "__main__":
    unittest.main()
