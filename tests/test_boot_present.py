from hashlib import sha256
import unittest

from scripts import boot_present as present


S = present.SECOND
ORIGIN = 1000 * S
NATIVE_FILE = "window-present-45-1-90000.csv"
BOOT = {"schema_version": 1, "platform": "pico", "clock": "CLOCK_BOOTTIME", "pid": 19,
        "start_ticks": 100000, "build_id": "12345", "cache_state": "warm",
        "process_created": {"earliest_ns": ORIGIN, "latest_ns": ORIGIN},
        "menu_ready": {"earliest_ns": ORIGIN + 20 * S, "latest_ns": ORIGIN + 20 * S}, "manual_waits": None}
WATCH = "age_s vfs_done vfs_last_s\n1 2 1.0\n4 3 2.0\n10 3 2.0\n14 4 10.0\n"


def bounds(ns):
    return {"earliest_ns": ns, "latest_ns": ns}


def csv(rows):
    lines = [present.fps.VKD3D_HEADER, *(f"{seq},{ns},1920,1080,1920,1080" for seq, ns in rows)]
    return ("\n".join(lines) + "\n").encode("ascii")


def evidence(data, **extra):
    return {"schema_version": 1, "pid": BOOT["pid"], "start_ticks": BOOT["start_ticks"],
            "present_file": NATIVE_FILE, "present_sha256": sha256(data).hexdigest(), **extra}


def stages(clock, start, split, end):
    return {"clock": clock, "stages": {"vfs4": {"start": bounds(start), "end": bounds(split)},
                                      "post_vfs4": {"start": bounds(split), "end": bounds(end)}}}


def pairs(wine_pid=45, max_offset="1019.10", last_qpc=119 * S):
    file = f"window-alloc-{wine_pid}-1-100000.csv"
    token = "clock-0000000000000019:1:2:"
    return (f"19 100000 {file} {token}0 1000.90 {101*S} 1001.10\n"
            f"19 100000 {file} {token}1 1018.90 {last_qpc} {max_offset}\n")


class BootPresentTest(unittest.TestCase):
    def test_phase_clipping_preserves_stalls_and_marks_sequence_holes(self):
        data = csv(((1, 100*S), (2, 100*S + 200_000_000), (3, 104*S), (5, 104*S + 400_000_000), (6, 108*S)))
        info = evidence(data, **stages(present.QPC, 100*S, 105*S, 108*S))
        report = present.analyze(BOOT, NATIVE_FILE, data, bounds=info)
        first = report["phases"]["vfs4"]["intervals"]
        last = report["phases"]["post_vfs4"]["intervals"]
        self.assertEqual(first["normal"]["duration_ns"], 200_000_000)
        self.assertEqual(first["sequence_missing"]["duration_ns"], 400_000_000)
        self.assertEqual(first["long_gap"]["duration_ns"] + last["long_gap"]["duration_ns"], 7_400_000_000)
        self.assertEqual(last["long_gap"]["longest_interval"]["sequence"], [5, 6])

    def test_boottime_offsets_do_not_extrapolate_and_report_partial_coverage(self):
        data = csv(((1, 100*S), (2, 107*S), (3, 117*S), (4, 120*S)))
        info = evidence(data, **stages(present.BOOTTIME, ORIGIN, ORIGIN + 10*S, ORIGIN + 20*S))
        out = present.analyze(BOOT, NATIVE_FILE, data, bounds=info, pairs=pairs())
        self.assertEqual(out["accepted_clock_pairs"], 1)
        self.assertEqual(out["phases"]["vfs4"]["covered_qpc_ranges_ns"], [(101*S, 109_890_000_001)])
        self.assertEqual(out["phases"]["post_vfs4"]["covered_qpc_ranges_ns"], [(110_100_000_000, 119*S)])
        self.assertGreater(out["phases"]["vfs4"]["uncovered_at_least_ns"], 0)

    def test_watch_without_clock_and_world_not_confirmed(self):
        data = csv(((1, 100*S), (2, 110*S), (3, 120*S)))
        out = present.analyze(BOOT | {"menu_ready": None}, NATIVE_FILE, data, bounds=evidence(data), watch=WATCH)
        self.assertEqual(out["phases"]["vfs4"]["status"], "unverified_coverage")
        self.assertEqual(out["phases"]["post_vfs4"]["status"], "missing_stage_bounds")
        with_end = present.analyze(BOOT | {"menu_ready": None}, NATIVE_FILE, data, bounds=evidence(data),
                                   watch=WATCH, world_end_ns=ORIGIN + 19*S, pairs=pairs())
        self.assertEqual(with_end["phases"]["post_vfs4"]["status"], "diagnostic")

    def test_ambiguous_clock_anchors_are_not_used(self):
        data = csv(((1, 100*S), (2, 110*S), (3, 120*S)))
        out = present.analyze(BOOT, NATIVE_FILE, data, bounds=evidence(data), watch=WATCH,
                              pairs=pairs(max_offset="1021.10"))
        self.assertEqual(out["clock_alignment"], "unverified")
        self.assertIsNone(out["phases"]["vfs4"]["intervals"])

    def test_invalid_identity_and_duplicate_sequence_are_rejected(self):
        data = csv(((1, 100*S), (2, 110*S), (3, 120*S)))
        for args in ({"bounds": evidence(data) | {"start_ticks": 8}},
                     {"bounds": evidence(data) | {"present_sha256": "0"*64}},
                     {"pairs": pairs(wine_pid=12), "bounds": evidence(data)}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                present.analyze(BOOT, NATIVE_FILE, data, watch=WATCH, **args)
        duplicate = csv(((1, 100*S), (1, 110*S)))
        with self.assertRaisesRegex(ValueError, "expected sequence"):
            present.analyze(BOOT, NATIVE_FILE, duplicate, watch=WATCH, bounds=evidence(duplicate))

    def test_partial_last_row_cannot_extend_coverage(self):
        data = csv(((1, 100*S), (2, 101*S))) + b"3,999999999999"
        out = present.analyze(BOOT, NATIVE_FILE, data,
                              bounds=evidence(data, **stages(present.QPC, 100*S, 102*S, 104*S)))
        self.assertTrue(out["dropped_unterminated_row"])
        self.assertEqual(out["phases"]["vfs4"]["covered_ns"], S)
        self.assertEqual(out["phases"]["post_vfs4"]["status"], "unverified_coverage")

    def test_scene_binds_digest_and_both_process_observations(self):
        data = csv(((1, 100*S), (2, 120*S)))
        process = {"pid": BOOT["pid"], "start_ticks": BOOT["start_ticks"], "verified": True}
        scene = {"schema_version": 1, "process": "FlightSimulator2024.exe", "source": "vkd3d-present",
                 "pid": BOOT["pid"], "timestamp_file_sha256": sha256(data).hexdigest(),
                 "hardware_video": {"start": process, "end": dict(process)}}
        self.assertEqual(present.analyze(BOOT, NATIVE_FILE, data, scene=scene, watch=WATCH, pairs=pairs())
                         ["clock_alignment"], "bounded_pairs")
        scene["hardware_video"]["end"]["start_ticks"] += 1
        with self.assertRaisesRegex(ValueError, "start tick"):
            present.analyze(BOOT, NATIVE_FILE, data, scene=scene, watch=WATCH)


if __name__ == "__main__":
    unittest.main()
