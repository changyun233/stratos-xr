from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from scripts import profile_stats_delta as profile


R = profile.READER


def page(slots, *, started=None, retired=0, dropped=0, peak=None, retired_values=0, wine=834, hz=19_200_000):
    live = len(slots)
    started = live + retired if started is None else started
    peak = live if peak is None else peak
    epoch = 2 * (started + retired + dropped)
    data = bytearray(R["FILE_BYTES"])
    R["HEADER"].pack_into(data, 0, R["MAGIC"], 1, R["HEADER"].size, R["FILE_BYTES"], R["SHM_OFFSET"], wine,
                          R["CAPACITY"], hz, epoch, started, retired, dropped, live, peak,
                          *([retired_values] * len(R["COUNTERS"])), 0)
    base = R["SHM_OFFSET"]
    first = R["STOCK_HEADER"].size
    slot_size = R["SLOT"].size
    R["STOCK_HEADER"].pack_into(data, base, 2, 2, slot_size, b"", first if live else 0, R["FILE_BYTES"] - base, 0)
    for i, (tid, value) in enumerate(slots):
        next_slot = first + (i + 1) * slot_size if i + 1 < live else 0
        R["SLOT"].pack_into(data, base + first + i * slot_size, next_slot, tid, *([value] * len(R["COUNTERS"])), 0)
    return bytes(data)


def bounds(first, last):
    return {"earliest_ns": first, "latest_ns": last}


class ProfileDeltaTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, data, start, **metadata):
        file = self.root / f"{name}.bin"
        file.write_bytes(data)
        sidecar = {"schema_version": 1, "clock": "CLOCK_BOOTTIME", "pid": 2073, "start_ticks": 8888,
                   "wine_pid": 834, "build_id": "27379955", "before": bounds(start, start + 9),
                   "after": bounds(start + 11, start + 20), "sha256": sha256(data).hexdigest(), **metadata}
        file.with_suffix(".json").write_text(json.dumps(sidecar), encoding="ascii")
        return file

    def compare(self, a, b, tid=None):
        return profile.analyze([profile.read(a), profile.read(b)], tid)["deltas"][0]

    def test_timer_units_and_wall_clock_bounds(self):
        a = self.write("a", page([(30, 0)], hz=19_200_000), 1000)
        b = self.write("b", page([(30, 192)], hz=19_200_000), 2000)
        result = self.compare(a, b, 30)
        self.assertEqual(result["elapsed_boottime"], {"min_ns": 980, "max_ns": 1020})
        self.assertEqual(result["totals"]["jit_ticks"], 192)
        self.assertEqual(result["timer_ns"]["jit"], 10000)
        self.assertNotIn("jit_attempt", result["timer_ns"])
        self.assertEqual(result["selected_thread"]["status"], "observed")
        self.assertEqual(result["selected_thread"]["timer_ns"]["jit"], 10000)

    def test_retirement_preserves_running_total_and_marks_missing_thread(self):
        a = self.write("a", page([(30, 5), (31, 10)]), 1000)
        b = self.write("b", page([(30, 9)], retired=1, retired_values=15, peak=2), 2000)
        result = self.compare(a, b, 31)
        self.assertEqual(result["totals"]["jit_attempt"], 9)
        self.assertEqual(result["lifecycle_delta"]["retired"], 1)
        self.assertEqual(result["selected_thread"]["status"], "unverified")
        retained = self.compare(a, b, 30)["selected_thread"]
        self.assertEqual(retained["status"], "observed")
        self.assertEqual(retained["counters"]["jit_attempt"], 4)

    def test_lifetime_overflow_and_tid_reuse_are_reported_without_per_thread_delta(self):
        a = self.write("a", page([(30, 5), (31, 10)]), 1000)
        b = self.write("b", page([(30, 13), (31, 3)], retired=1, retired_values=12, dropped=1), 2000)
        result = self.compare(a, b, 30)
        self.assertEqual(result["totals"]["disk_hit"], 13)
        self.assertEqual(result["coverage"], "dropped_registrations_observed")
        self.assertEqual(result["selected_thread"]["status"], "unverified")
        self.assertNotIn("counters", result["selected_thread"])
        self.assertEqual(result["lifecycle_delta"]["dropped"], 1)

    def test_no_new_activity_is_valid_and_zero_is_not_guessed(self):
        blob = page([(30, 5)])
        a = self.write("a", blob, 1000)
        b = self.write("b", blob, 2000)
        self.assertEqual(self.compare(a, b)["totals"]["jit_ticks"], 0)

    def test_bad_export_bytes_and_wine_id_are_rejected(self):
        for options in ({"sha256": "0" * 64}, {"wine_pid": 835}, {"clock": "wine-qpc"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                profile.read(self.write("bad", page([(30, 5)]), 1000, **options))
        payload = bytearray(page([(30, 5)]))
        struct.pack_into("<Q", payload, R["EPOCH_OFFSET"], 3)
        with self.assertRaisesRegex(ValueError, "Inconsistent thread totals"):
            profile.read(self.write("odd", bytes(payload), 1000))

    def test_wrong_launch_nonmonotonic_counters_and_capture_overlap_fail(self):
        a = self.write("a", page([(30, 10)]), 1000)
        cases = ((page([(30, 19)]), 2000, {"start_ticks": 99}),
                 (page([(30, 19)]), 1005, {}), (page([(30, 9)]), 2000, {}),
                 (page([(30, 19)], hz=20_000_000), 2000, {}),
                 (page([(31, 19)]), 2000, {}), (page([(30, 19)], retired_values=2), 2000, {}))
        for blob, start, sidecar in cases:
            with self.subTest(start=start, sidecar=sidecar), self.assertRaises(ValueError):
                self.compare(a, self.write("b", blob, start, **sidecar))

    def test_cli_writes_totals_without_dumping_live_threads(self):
        a = self.write("a", page([(30, 5)]), 1000)
        b = self.write("b", page([(30, 15)]), 2000)
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            self.assertEqual(profile.main([str(a), str(b)]), 0)
        converted = json.loads(out.getvalue())
        self.assertNotIn("threads", out.getvalue())
        self.assertNotIn("selected_thread", converted["deltas"][0])
        self.assertEqual(converted["deltas"][0]["totals"]["jit_attempt"], 10)


if __name__ == "__main__":
    unittest.main()
