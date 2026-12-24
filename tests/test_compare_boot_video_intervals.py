import unittest

from scripts import boot_compare
from scripts import compare_boot_video_intervals as compare

SECOND = 10**9


def sample(age, faults):
    return {"kind":"sample","first_ns":age*SECOND,"last_ns":age*SECOND+SECOND//10,
            "minor_faults":faults}


class BootVideoCompareTest(unittest.TestCase):
    def test_inner_and_outer_bound_the_interval_without_interpolation(self):
        first,last = [21*SECOND,22*SECOND],[52*SECOND,53*SECOND]
        stream = [sample(19,100),sample(23,130),sample(28,160),sample(33,180),sample(38,220),
                  sample(43,280),sample(48,310),sample(54,350)]
        result = compare.interval_summary(
            {"reported_frames":900,"log_report_span_ns":29*SECOND,"observed_restarts":0},
            stream,first,last,boot_compare.Bounds(10*SECOND,80*SECOND),
        )
        self.assertEqual(result["video_observation_ns"],[30*SECOND,32*SECOND])
        self.assertEqual(result["inner_samples"]["delta"]["minor_faults"],180)
        self.assertEqual(result["outer_samples"]["delta"]["minor_faults"],250)
        self.assertEqual(result["rate_bounds"]["minor_faults"],[5.62,8.33])
        self.assertIsNone(result["rate_bounds"]["major_faults"])

    def test_missing_endpoint_or_reset_gives_no_comparison_rate(self):
        first,last = [21*SECOND,22*SECOND],[52*SECOND,53*SECOND]
        stream = [sample(19,100),sample(23,130),sample(28,160),sample(33,80),sample(38,220),
                  sample(43,280),sample(48,310)]
        result = compare.interval_summary(
            {"reported_frames":930,"log_report_span_ns":29*SECOND,"observed_restarts":0},
            stream,first,last,boot_compare.Bounds(10*SECOND,80*SECOND),
        )
        self.assertIsNone(result["outer_samples"])
        self.assertIsNone(result["inner_samples"]["delta"]["minor_faults"])
        self.assertIsNone(result["rate_bounds"]["minor_faults"])

    def test_rejects_a_different_run_or_phase_boundary(self):
        interval = {"run_key":"same","start_boottime_ns":[21,22],"end_boottime_ns":[52,53]}
        with self.assertRaisesRegex(ValueError,"local launch"):
            compare.read_interval(interval,"different",boot_compare.Bounds(10,80))
        with self.assertRaisesRegex(ValueError,"VFS4 boundary"):
            compare.read_interval(interval,"same",boot_compare.Bounds(22,53))
        self.assertEqual(compare.read_interval(interval,"same",boot_compare.Bounds(21,53)),
                         ([21,22],[52,53]))
