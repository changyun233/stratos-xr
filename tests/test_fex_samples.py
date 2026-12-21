import unittest

from scripts.fex_samples import summarize


class FexSamplesTest(unittest.TestCase):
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
