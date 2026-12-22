import unittest
from unittest.mock import patch

from scripts.fex_samples import samples, summarize


class FexSamplesTest(unittest.TestCase):
    @patch("scripts.fex_samples.subprocess.check_output", return_value="base,bytes,pc,n\n")
    def test_restrict_to_one_hardware_timebase(self, query):
        samples("trace", 4)
        self.assertNotIn("s.perf_session_id", query.call_args.args[0][-1])
        self.assertIn("m.end > m.start AND f.rel_pc >= 0", query.call_args.args[0][-1])
        for sid in (0, 1):
            samples("trace", 4, sid)
            self.assertIn(f"t.tid = 4 AND s.perf_session_id = {sid}", query.call_args.args[0][-1])
        for invalid in (True, -1, "0"):
            with self.assertRaises(ValueError):
                samples("trace", 4, invalid)
        self.assertEqual(query.call_count, 3)

    def test_mapped_leaves_include_other_code_but_do_not_symbolize_it(self):
        rows = [
            dict(base="16", bytes="4096", pc="17", n="3"),
            dict(base="16", bytes="4096", pc="32", n="2"),
            dict(base="16", bytes="4096", pc="0", n="1"),
            dict(base="16", bytes="4096", pc="3000", n="4"),
            dict(base="32", bytes="12288", pc="17", n="7"),
        ]
        total, hits = summarize(rows, 16, 3000, {16: "start", 32: "end"})
        self.assertEqual(total, 17)
        self.assertEqual(hits, {"start": 3, "end": 2, "<unresolved>": 5})

    def test_reject_mismatched_mapping_or_empty_samples(self):
        for size in (1024, 16384):
            with self.assertRaises(ValueError):
                summarize([dict(base=1, bytes=size, pc=0, n=1)], 1, 4096, {0: "start"})
        with self.assertRaises(ValueError):
            summarize([], 1, 4096, {0: "start"})
