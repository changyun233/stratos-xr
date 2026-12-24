import unittest

from scripts import aot_sweep as sweep


def fixture(trial):
    lines = ["EVSHIM starting up"]
    for length in sweep.order(trial):
        for i in range(1, 9):
            lines.append(f"length={length} round={i} x64_ns=20.00 arm64ec_ns=10.00 checksum=0000000000000001")
        lines.append(f"length={length} median_x64_ns=20.00 median_arm64ec_ns=10.00 delta_ns=-10.00")
    return "\n".join(lines)


class SweepTest(unittest.TestCase):
    def test_only_contiguous_tail_with_margin_and_wins(self):
        trials = [sweep.parse(fixture(i), i) for i in (1, 2, 3)]
        trials[0][80] = (10.5, 10, 8, "0000000000000001")
        trials[2][112] = (13, 10, 5, "0000000000000001")
        result = sweep.summarize(trials)
        self.assertEqual(result["first_consistent_tested_size"], 128)
        by_length = {x["length"]: x for x in result["measurements"]}
        self.assertFalse(by_length[80]["consistent"])
        self.assertTrue(by_length[96]["consistent"])
        trials[1][4096] = (10, 11, 3, "0000000000000001")
        self.assertIsNone(sweep.summarize(trials)["first_consistent_tested_size"])

    def test_refuse_malformed_or_misordered(self):
        text = fixture(1)
        for bad in (fixture(2), text.replace("round=2", "round=3", 1),
                    text.replace("20.00", "0.00", 1), text.replace("delta_ns=-10", "delta_ns=-4", 1),
                    text.replace("0000000000000001", "0000000000000002", 1), text + "\nlength=1"):
            with self.assertRaises(ValueError):
                sweep.parse(bad, 1)

    def test_reject_cross_trial_disagreement(self):
        trials = [sweep.parse(fixture(i), i) for i in (1, 2, 3)]
        trials[1][4] = (20, 10, 8, "0000000000000003")
        with self.assertRaisesRegex(ValueError, "differ between trials"):
            sweep.summarize(trials)

    def test_policy_checks_threshold_and_medians(self):
        lines = []
        for mix in (95, 75, 50, 10):
            lines.extend(f"mix={mix} round={r} x64_ns=30 arm64ec_ns=22 hybrid_ns=20 checksum=0000000000000033"
                         for r in range(1, 10))
            lines.append(f"mix={mix} short_calls=800 threshold=112 median_x64_ns=30 "
                         "median_arm64ec_ns=22 median_hybrid_ns=20")
        text = "\n".join(lines)
        self.assertEqual(sweep.parse_policy(text, 1, 112)[95], (30, 22, 20))
        with self.assertRaises(ValueError):
            sweep.parse_policy(text, 1, 192)
        with self.assertRaises(ValueError):
            sweep.parse_policy(text.replace("median_hybrid_ns=20", "median_hybrid_ns=17"), 1, 112)
