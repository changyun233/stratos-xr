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
CAUSE_KEYS = (
    "lookup", "skipped_exec", "skipped_watch", "debug_enter", "debug_leave", "debug_change",
    "private_alloc", "shared_alloc", "private_bytes", "full_flush", "ir_success",
    "guest_instructions", "one_instruction", "code_bytes", "private_full", "other_flush",
)
EXEC_KEYS = ("partial", "bounds", "link", "caller", "host_code", "page_alignment", "missing_page", "signal_ref",
             "private_buffer", "orphan_link", "untracked_previous", "link_retry")
EXEC_TIMING_KEYS = (
    "attempts", "blocks_validated", "blocks_classified", "links_validated", "links_delinked", "keys_erased",
    "prepare_ticks", "lock_wait_ticks", "validate_erase_ticks", "clear_local_or_full_ticks", "unlock_ticks", "callret_ticks",
)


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


def with_causes(page_data, values, *, magic=b"STFXWHY1", version=1, size=144):
    data = bytearray(page_data)
    struct.pack_into("<8sII16Q", data, 256, magic, version, size, *values)
    return bytes(data)


def with_exec_pages(page_data, values):
    data = bytearray(page_data)
    struct.pack_into("<8sII12Q", data, 512, b"STFXEPX1", 1, 112, *values)
    return bytes(data)


def with_exec_timing(page_data, values, *, magic=b"STFXTMX1", version=1, size=208):
    data = bytearray(page_data)
    struct.pack_into("<8sII24Q", data, 640, magic, version, size, *values)
    return bytes(data)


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
        result = self.compare(a, b)
        self.assertEqual(result["totals"]["jit_ticks"], 0)
        self.assertNotIn("causes", result)
        self.assertNotIn("causes", R["read"](a, 834))

    def test_causes_decode_fixed_layout_with_independent_unsigned_values(self):
        # Deliberately use unrelated counters, as a live snapshot can straddle updates.
        values = [2, 20, 7, 0, 18, 14, 12, 1, (1 << 64) - 1, 8, 3, 5, 6, 37, 9, 10]
        blob = with_causes(page([(30, 5)]), values)
        sample = self.write("causes", blob, 1000)
        decoded = R["read"](sample, 834)
        self.assertEqual(decoded["causes"], dict(zip(CAUSE_KEYS, values, strict=True)))
        self.assertEqual(decoded["version"], 1)
        self.assertEqual(decoded["totals"]["jit_attempt"], 5)
        self.assertNotIn("causes", decoded["threads"][0])

    def test_malformed_extension_does_not_look_like_legacy_page(self):
        for options in ({"magic": b"STFXWHY2"}, {"version": 2}, {"size": 152}, {"magic": b"", "version": 0, "size": 0}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "profile causes extension"):
                R["decode"](with_causes(page([]), range(16), **options))

    def test_causes_delta_across_lifecycles_remains_process_wide(self):
        start = [i * 5 for i in range(16)]
        growth = [31 - i if i % 2 else 0 for i in range(16)]
        end = [a + b for a, b in zip(start, growth, strict=True)]
        a = self.write("a", with_causes(page([(30, 9)]), start), 1000)
        b = self.write("b", with_causes(page([(30, 19), (31, 3)], retired=1, retired_values=10), end), 2000)
        result = self.compare(a, b, 30)
        self.assertEqual(result["causes"], dict(zip(CAUSE_KEYS, growth, strict=True)))
        self.assertEqual(result["totals"]["jit_attempt"], 23)
        self.assertEqual(result["selected_thread"]["status"], "unverified")
        self.assertNotIn("causes", result["selected_thread"])
        self.assertNotIn("private_bytes", result["timer_ns"])

    def test_causes_zero_is_observed_but_one_missing_endpoint_is_not_zero(self):
        base = page([(30, 5)])
        extended = with_causes(base, [0] * 16)
        first = self.write("a", extended, 1000)
        next_legacy = self.write("b", base, 2000)
        later_extension = self.write("c", extended, 3000)
        self.assertEqual(self.compare(first, later_extension)["causes"], dict.fromkeys(CAUSE_KEYS, 0))
        self.assertNotIn("causes", self.compare(first, next_legacy))
        self.assertNotIn("causes", self.compare(next_legacy, later_extension))

    def test_causes_counter_regression_is_rejected(self):
        base = page([(30, 5)])
        a = self.write("a", with_causes(base, [1] * 16), 1000)
        b = self.write("b", with_causes(base, [2] * 15 + [0]), 2000)
        with self.assertRaisesRegex(ValueError, "profile causes counters went backwards"):
            self.compare(a, b)

    def test_exec_pages_is_a_process_wide_delta(self):
        base = with_causes(page([(30, 5)]), [0] * 16)
        before = self.write("a", with_exec_pages(base, [0] * 12), 1000)
        unchanged = self.write("b", with_exec_pages(base, [0] * 12), 2000)
        after = self.write("c", with_exec_pages(base, range(12)), 3000)
        self.assertEqual(self.compare(before, unchanged)["exec_pages"], dict.fromkeys(EXEC_KEYS, 0))
        result = self.compare(unchanged, after, 30)
        self.assertEqual(result["exec_pages"], dict(zip(EXEC_KEYS, range(12), strict=True)))
        self.assertNotIn("exec_pages", result["selected_thread"])

    def test_exec_pages_regression_is_rejected(self):
        base = with_causes(page([(30, 5)]), [0] * 16)
        a = self.write("a", with_exec_pages(base, [1] * 12), 1000)
        b = self.write("b", with_exec_pages(base, [2] * 11 + [0]), 2000)
        with self.assertRaisesRegex(ValueError, "exec_pages counters went backwards"):
            self.compare(a, b)

    def test_exec_pages_missing_at_either_endpoint_is_rejected(self):
        base = with_causes(page([(30, 5)]), [0] * 16)
        present = with_exec_pages(base, [0] * 12)
        for first, last in ((base, present), (present, base)):
            a = self.write("a", first, 1000)
            b = self.write("b", last, 2000)
            with self.assertRaisesRegex(ValueError, "exec_pages extension is missing from one export"):
                self.compare(a, b)

    def test_exec_timing_decode_and_header_validation(self):
        causes = with_causes(page([]), [0] * 16)
        base = with_exec_pages(causes, [0] * 12)
        words = [*range(23), (1 << 64) - 1]
        decoded = R["decode"](with_exec_timing(base, words))
        self.assertEqual(decoded["exec_timing"], {
            "retained": dict(zip(EXEC_TIMING_KEYS, words[:12], strict=True)),
            "fallback": dict(zip(EXEC_TIMING_KEYS, words[12:], strict=True)),
        })
        self.assertNotIn("exec_timing", R["decode"](base))
        for options in ({"magic": b"STFXTMX2"}, {"version": 2}, {"size": 216}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "exec_timing extension"):
                R["decode"](with_exec_timing(base, words, **options))
        with self.assertRaisesRegex(ValueError, "exec_timing extension"):
            R["decode"](with_exec_timing(causes, words))

    def test_exec_timing_differences_and_units_per_bucket(self):
        base = with_exec_pages(with_causes(page([(30, 5)]), [0] * 16), [0] * 12)
        before = self.write("a", with_exec_timing(base, [100] * 24), 1000)
        steady = self.write("b", with_exec_timing(base, [100] * 24), 2000)
        zero = dict.fromkeys(EXEC_TIMING_KEYS, 0)
        self.assertEqual(self.compare(before, steady)["exec_timing"], {"retained": zero, "fallback": zero})
        retained = [2, 20, 19, 18, 17, 16, 192, 384, 576, 768, 960, 1152]
        fallback = [1, 10, 9, 8, 7, 6, 384, 576, 768, 960, 1152, 1344]
        after = self.write("c", with_exec_timing(base, [100 + value for value in retained + fallback]), 3000)
        result = self.compare(steady, after, 30)
        self.assertEqual(result["exec_timing"], {
            "retained": dict(zip(EXEC_TIMING_KEYS, retained, strict=True)),
            "fallback": dict(zip(EXEC_TIMING_KEYS, fallback, strict=True)),
        })
        self.assertEqual(result["exec_timing_ns"]["retained"], {
            "prepare": 10000, "lock_wait": 20000, "validate_erase": 30000,
            "clear_local_or_full": 40000, "unlock": 50000, "callret": 60000,
        })
        self.assertEqual(result["exec_timing_ns"]["fallback"]["prepare"], 20000)
        self.assertNotIn("exec_timing", result["selected_thread"])

    def test_exec_timing_requires_both_endpoints_and_monotonic_counters(self):
        base = with_exec_pages(with_causes(page([]), [0] * 16), [0] * 12)
        present = with_exec_timing(base, [1] * 24)
        for first, last in ((base, present), (present, base)):
            a = self.write("a", first, 1000)
            b = self.write("b", last, 2000)
            with self.assertRaisesRegex(ValueError, "exec_timing extension is missing from one export"):
                self.compare(a, b)
        a = self.write("a", present, 1000)
        b = self.write("b", with_exec_timing(base, [2] * 23 + [0]), 2000)
        with self.assertRaisesRegex(ValueError, "exec_timing fallback counters went backwards"):
            self.compare(a, b)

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
        a = self.write("a", with_causes(page([(30, 5)]), range(16)), 1000)
        b = self.write("b", with_causes(page([(30, 15)]), range(1, 17)), 2000)
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            self.assertEqual(profile.main([str(a), str(b)]), 0)
        converted = json.loads(out.getvalue())
        self.assertNotIn("threads", out.getvalue())
        self.assertNotIn("selected_thread", converted["deltas"][0])
        self.assertEqual(converted["deltas"][0]["totals"]["jit_attempt"], 10)
        self.assertEqual(converted["deltas"][0]["causes"], dict.fromkeys(CAUSE_KEYS, 1))
        self.assertNotIn("exec_pages", converted["deltas"][0])
        self.assertNotIn("exec_timing", converted["deltas"][0])


if __name__ == "__main__":
    unittest.main()
