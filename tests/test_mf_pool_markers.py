import unittest

from scripts.mf_pool_markers import parse_markers, summarize


def row(hits, misses=1, evict=0, closed=0, *, length=12441600):
    return (f"stratos-mf-pool v=1 length={length} hits={hits} misses={misses} "
            f"evict={evict} closed={closed}\n").encode()


class PoolMarkerTest(unittest.TestCase):
    def test_duplicate_snapshots_do_not_double_count_closes_or_requests(self):
        first = row(0) + row(63)
        full = first + row(7454, closed=1)
        report = summarize([("first", first), ("followup", full), ("copied", full)])
        self.assertEqual([item["report_lines"] for item in report["snapshots"]], [2, 3, 3])
        closed, = report["formats"]["NV12"]["distinct_closed_reports"]
        self.assertEqual(closed["requests"], 7455)
        self.assertAlmostEqual(closed["hit_share_of_counted_requests"], 7454 / 7455)
        self.assertTrue(report["reuse_observed_in_closed_report"])

    def test_interleaved_resets_and_missing_periodic_markers_have_no_instance_inference(self):
        data = row(191) + row(0) + row(212, closed=1) + row(63) + row(245, length=33177600)
        report = summarize([("interleaved", data)])
        self.assertEqual(report["formats"]["NV12"]["largest_hit_witness"]["hits"], 212)
        self.assertTrue(report["formats"]["NV12"]["open_reports_observed"])
        self.assertEqual(report["formats"]["BGRA"]["distinct_closed_reports"], [])
        self.assertTrue(report["reuse_observed"])

    def test_empty_and_open_only_remain_distinct_from_closed_use(self):
        self.assertFalse(summarize([("empty", b"\n")])["reuse_observed"])
        report = summarize([("live", row(127))])
        self.assertTrue(report["reuse_observed"])
        self.assertFalse(report["reuse_observed_in_closed_report"])

    def test_rejects_truncated_foreign_and_out_of_range_records(self):
        for bad in (row(0)[:-1], b"process=123\n", row(2**32), row(1, closed=2), row(1, length=12345678)):
            with self.subTest(data=bad), self.assertRaises(ValueError):
                parse_markers(bad)
        self.assertEqual(len(parse_markers(row(0).replace(b"\n", b"\r\n"))), 1)


if __name__ == "__main__":
    unittest.main()
