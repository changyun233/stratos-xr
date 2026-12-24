import struct
import unittest

from scripts.jit_origin import read_snapshot


def capture(*, final=True, gate=None):
    data = struct.pack("<8sII4Q", b"STFXORG1", 1, 288, 84, 24_000_000, int(final),
                       int(final) << 63 if gate is None else gate)
    data += struct.pack("<10Q", 10, 200, 600, 1000, 2, 1, 1, 1, 350, 510)
    data += struct.pack("<10Q", 8, 900, 1500, 4500, 0, 0, 0, 0, 1500, 4500)
    data += struct.pack("<10Q", 2, 3, 626, 101, 0, 0, 0, 2, 0, 0)
    return data.ljust(4096, b"\0")


class JitOriginTest(unittest.TestCase):
    def test_final_aggregates_origins_and_guard_filtered_totals(self):
        parsed = read_snapshot(capture(), expected_pid=84)
        self.assertEqual(parsed["state"], "final")
        self.assertEqual(parsed["total"]["units"], 20)
        self.assertEqual(parsed["total"]["compile_ticks"], 5601)
        self.assertEqual(parsed["origins"]["unknown"]["units"], 2)
        self.assertEqual(parsed["main_candidate_units_upper_bound"], 5)
        self.assertEqual(parsed["main_candidate_host_bytes_upper_bound"], 350)
        self.assertEqual(parsed["main_candidate_compile_ticks_upper_bound"], 510)

    def test_live_requires_two_identical_idle_writer_reads(self):
        data = capture(final=False)
        self.assertEqual(read_snapshot(data, confirmation=data)["state"], "live")
        with self.assertRaisesRegex(ValueError, "identical idle-writer"):
            read_snapshot(data)
        with self.assertRaisesRegex(ValueError, "identical idle-writer"):
            read_snapshot(data, confirmation=data[:-1] + b"x")
        busy = capture(final=False, gate=1)
        with self.assertRaisesRegex(ValueError, "identical idle-writer"):
            read_snapshot(busy, confirmation=busy)

    def test_refuses_bad_capture_identity_and_finalize_gate(self):
        with self.assertRaisesRegex(ValueError, "PID"):
            read_snapshot(capture(), expected_pid=85)
        with self.assertRaisesRegex(ValueError, "writer gate"):
            read_snapshot(capture(gate=0))
        for bad in (capture()[:288], capture() + b"\0", b"STFXJIT1" + capture()[8:], capture()[:-1] + b"x"):
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                read_snapshot(bad)

    def test_refuses_inconsistent_guard_and_unguarded_totals(self):
        for field, value in ((4, 9), (8, 601), (9, 1001)):
            data = bytearray(capture())
            struct.pack_into("<Q", data, 48 + field * 8, value)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "guard"):
                read_snapshot(bytes(data))


if __name__ == "__main__":
    unittest.main()
