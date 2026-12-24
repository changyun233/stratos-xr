import unittest
from scripts import boot_jit as jit


def raw(*entries):
    return bytes(1024) + jit.LOG.pack(b"STFXJIT1", len(entries), *entries, *([0] * (382 - len(entries))))


class BufferGenerations(unittest.TestCase):
    def test_append_retire_and_reuse(self):
        first = jit.entries(raw(11, 21))
        second = jit.entries(raw(11 | jit.RETIRED, 21, 11))
        self.assertEqual(jit.stable(first, second), {21: 1})
        self.assertEqual(jit.stable(second, second), {21: 1, 11: 2})
        for after in ([11], [11, 9], [11, 21, 11]):
            with self.assertRaises(ValueError):
                jit.stable(second, after)
        with self.assertRaises(ValueError):
            jit.stable([11, 11], [11, 11])

    def test_bad_or_truncated_log(self):
        for data in (raw(0), raw(2), raw(1).replace(b"STFXJIT1", b"badmagic"),
                     bytes(1024) + jit.LOG.pack(b"STFXJIT1", 383, *([1] * 382))):
            with self.assertRaises(ValueError):
                jit.entries(data)

    def test_exact_mapping_and_previous_hot_buckets(self):
        base = 1 << 32
        size = 16777216 - 4096
        tags = {jit.tag(base, size): 3}
        row = dict(event="cpu-cycles", role="worker", base=base, bytes=size, n=7, bucket=3, category="anonymous")
        previous = {}
        rows = [row, dict(row, n=4, bytes=size+1), dict(row, base=base+4096, n=1),
                dict(row, category="named", n=5), dict(row, category="missing", n=2)]
        result, = jit.summarize(rows, tags, previous)
        self.assertEqual((result["total"], result["fex_buffer"], result["anonymous"]), (19, 7, 5))
        self.assertIsNone(result["previous_top8_samples"])
        result, = jit.summarize(rows, tags, previous)
        self.assertEqual(result["previous_top8_samples"], 7)
        result, = jit.summarize(rows, {jit.tag(base, size): 4}, previous)
        self.assertEqual(result["previous_top8_samples"], 0)
