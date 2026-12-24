import struct
import unittest

from scripts.jit_scope import read_scope


def fixture(*, final=True):
    header = struct.pack("<8sII10Q", b"STFXSCP1", 1, 264, 42, 19_200_000, int(final),
                         int(final) << 63, 12, 100, 11, 1, 1, 0)
    buckets = (4, 6, 20, 32, 8, 9, 12, 9)
    results = (2, 0, 8, 1, 1)
    return (header + struct.pack("<21Q", *buckets, *results, *(value ** 2 for value in buckets))).ljust(4096, b"\0")


class JitScopeTest(unittest.TestCase):
    def test_scope_partitions_elapsed_ticks_and_attempts(self):
        parsed = read_scope(fixture(), expected_pid=42)
        self.assertEqual(parsed["state"], "final")
        self.assertEqual(parsed["seconds"], 100 / 19_200_000)
        self.assertEqual(parsed["buckets"]["compile_discarded"]["ticks"], 8)
        self.assertEqual(parsed["attempts"], 11)
        self.assertEqual(parsed["retries"], 1)
        self.assertEqual(parsed["results"]["compiled"], 8)

    def test_sample_weights_small_samples_and_invalid_sampling_period(self):
        raw = bytearray(fixture())
        struct.pack_into("<Q", raw, 80, 64)
        parsed = read_scope(raw)
        self.assertEqual(parsed["estimated_calls"], 768)
        self.assertEqual(parsed["buckets"]["precompile"]["estimated_seconds"], 256 / 19_200_000)
        self.assertIsNone(parsed["buckets"]["precompile"]["approximate_standard_error_seconds"])
        struct.pack_into("<Q", raw, 80, 3)
        with self.assertRaisesRegex(ValueError, "sampling"):
            read_scope(raw)

    def test_live_needs_identical_reads_and_idle_writer_gate(self):
        raw = fixture(final=False)
        self.assertEqual(read_scope(raw, confirmation=raw)["state"], "live")
        for confirm in (None, fixture()):
            with self.assertRaises(ValueError):
                read_scope(raw, confirmation=confirm)
        busy = bytearray(raw)
        struct.pack_into("<Q", busy, 40, 1)
        with self.assertRaisesRegex(ValueError, "idle-writer"):
            read_scope(busy, confirmation=busy)

    def test_rejects_bad_format_pid_completion_and_unbalanced_totals(self):
        with self.assertRaisesRegex(ValueError, "PID"):
            read_scope(fixture(), expected_pid=41)
        for offset, value, error in ((40, 0, "gate"), (56, 99, "partition"), (64, 10, "partition"),
                                     (160, 1, "partition"), (272, 1, "reserved")):
            raw = bytearray(fixture())
            struct.pack_into("<Q", raw, offset, value)
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, error):
                read_scope(raw)
        with self.assertRaisesRegex(ValueError, "page size"):
            read_scope(fixture()[:-1])
