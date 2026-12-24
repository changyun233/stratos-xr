import struct
import unittest
from unittest.mock import patch

from scripts import boot_ir, boot_jit


class TestIR(unittest.TestCase):
    @patch.object(boot_ir, "SIZE", 8192)
    def test_table(self):
        data = bytearray(8192)
        struct.pack_into("<4s7I", data, 0, b"FXIR", 13, 1, 0, 6144, 2048, 4096, 2048)
        self.assertEqual(boot_ir.ranges(data, 13, 2), [(6144, 2048), (4096, 2048)])
        with self.assertRaises(ValueError):
            boot_ir.ranges(data, 14, 2)
        for start, length in [(4095, 1), (4096, 2049), (8192, 4), (1, 0)]:
            struct.pack_into("<II", data, 24, start, length)
            with self.assertRaises(ValueError):
                boot_ir.ranges(data, 13, 2)

    def test_ir_counts_preserve_bucket_and_role(self):
        ops = object.__new__(boot_ir.Operations)
        ops.spans = [(4096, 256), (0, 0)]
        ops.data = bytes(4096) + bytes([1, 2] * 128)
        ops.names = ["unclassified", "LOADMEM", "ADD"]
        self.assertEqual(ops.lookup(1, 1024, 0), "untracked")
        for size, offset in [(512, 0), (1024, -4), (1024, 3), (1024, 1024)]:
            with self.assertRaises(ValueError):
                ops.lookup(0, size, offset)
        row = dict(base=4096, bytes=1024, role="worker", event="cpu-cycles", category="anonymous")
        rows = [dict(row, bucket=i * 64, n=3) for i in range(9)]
        rows.append(dict(row, bucket=4, n=2))
        rows.append(dict(row, base=8192, bucket=0, n=5))
        result, = boot_jit.summarize(rows, {boot_jit.tag(4096, 1024): 0}, operations=ops)
        self.assertEqual(result["ir"], {"LOADMEM": 27, "ADD": 2})
        self.assertEqual(result["top8_ir"], {"LOADMEM": 24, "ADD": 2})
        self.assertEqual(result["anonymous"], 5)
        self.assertEqual(result["buckets"], 9)
