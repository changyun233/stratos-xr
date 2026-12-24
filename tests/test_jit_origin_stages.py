import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from scripts import pico_boot
from scripts.jit_origin_stages import analyze, compare_final
from scripts.jit_origin import read_snapshot
from test_fex_profile_device import R, page
from test_jit_origin import capture


def bounds(start):
    return {"earliest_ns": start, "latest_ns": start + 9_999_999}


class JitOriginStagesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def write(self, phase, start, count, *, final=False, frequency=24_000_000, **changes):
        raw = bytearray(capture(final=final))
        struct.pack_into("<Q", raw, 24, frequency)
        counters = struct.unpack_from("<30Q", raw, 48)
        struct.pack_into("<30Q", raw, 48, *(counter * count for counter in counters))
        identity = pico_boot.Identity(90, 100, 100, "1234")
        now = pico_boot.parse_uptime(b"2.00 0.00\n")
        boot = pico_boot.boot_record(pico_boot.observe(identity, now), "unknown")
        self.assertNotIn("ticks_per_second", boot)
        metadata = {
            **boot, "wine_pid": 84, "ticks_per_second": identity.ticks_per_second,
            "fex_sha256": "a" * 64, "before": bounds(start),
            "after": bounds(start + 20_000_000),
            "finalized": final, "stable_reads": 2, "normal_exit": final,
            "shutdown_complete": final, "game_exit_code": 0 if final else None,
            "sha256": hashlib.sha256(raw).hexdigest(),
            **changes,
        }
        if final:
            metadata.setdefault("last_live_sha256", getattr(self, "last_live_sha256", None))
        else:
            self.last_live_sha256 = metadata["sha256"]
        (self.directory / f"{phase}.bin").write_bytes(raw)
        (self.directory / f"{phase}.json").write_text(json.dumps(metadata))

    def test_stage_delta_and_clock_brackets(self):
        self.write("first", 2 * 10**9, 1)
        self.write("vfs4", 4 * 10**9, 3)
        self.write("final", 4_020_000_000, 4, final=True)
        report = analyze(self.directory)
        self.assertEqual(report["missing_live_stages"], ["vfs3", "start", "menu"])
        self.assertEqual(report["final_status"], "included")
        first, vfs4, final = report["stages"]
        self.assertEqual(first["counts"]["unknown"]["units"], 2)
        self.assertEqual(vfs4["counts"]["main_exe"]["excluded_units"]["guarded_execution"], 4)
        self.assertEqual(vfs4["elapsed_bounds_ns"], {"min_ns": 1_970_000_001, "max_ns": 2_029_999_999})
        self.assertEqual(vfs4["counts"]["main_candidate_upper_bound"], {
            "units": 10, "host_bytes": 700, "compile_ticks": 1020,
            "compile_seconds": 1020 / 24_000_000,
            "unit_share_of_origin_completed": 10 / 40,
            "compile_share_of_origin_ticks": 1020 / 11202,
        })
        self.assertEqual(final["elapsed_bounds_ns"]["min_ns"], 0)
        self.assertEqual(final["counts"]["other_image"]["units"], 8)

    def test_exit_marker_supplies_separate_lower_bound(self):
        self.write("first", 2 * 10**9, 1)
        self.write("final", 3 * 10**9, 4, final=True, exit_mark=True)
        final = analyze(self.directory)["stages"][-1]
        self.assertEqual(final["terminal_boundary"], "pre_close_marker")
        self.assertEqual(final["elapsed_bounds_ns"]["min_ns"], 970_000_001)
        self.write("final", 3 * 10**9, 4, final=True)
        with self.assertRaisesRegex(ValueError, "boundary"):
            analyze(self.directory)

    def test_unbound_or_unfinalized_terminal_stage_is_excluded(self):
        self.write("first", 2 * 10**9, 1)
        self.write("final", 4 * 10**9, 4)
        report = analyze(self.directory)
        self.assertEqual(report["final_status"], "unfinalized_excluded")
        self.assertEqual(len(report["stages"]), 1)
        self.write("final", 4 * 10**9, 4, final=True, normal_exit=False)
        self.assertEqual(analyze(self.directory)["final_status"], "exit_unverified_excluded")
        self.write("final", 4 * 10**9, 4, final=True, game_exit_code=False)
        self.assertEqual(analyze(self.directory)["final_status"], "exit_unverified_excluded")

    def test_paired_legacy_comparison_checks_digest_and_frequency(self):
        self.write("first", 2 * 10**9, 1)
        self.write("final", 2_020_000_000, 2, final=True)
        raw = bytearray(page(wine=84, value=12_000))
        struct.pack_into("<Q", raw, 32, 24_000_000)
        R.CAUSES_HEADER.pack_into(raw, R.CAUSES_OFFSET, R.CAUSES_MAGIC, 1, R.CAUSES_HEADER.size, *range(16))
        R.EXEC_HEADER.pack_into(raw, R.EXEC_OFFSET, R.EXEC_MAGIC, 1, R.EXEC_HEADER.size, *range(12))
        (self.directory / "final.profile.bin").write_bytes(raw)
        metadata = {
            "wine_pid": 84, "source": "jit-origin", "layout": "oryon-10x",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "origin_sha256": hashlib.sha256((self.directory / "final.bin").read_bytes()).hexdigest(),
        }
        sidecar = self.directory / "final.profile.json"
        sidecar.write_text(json.dumps(metadata))
        paired = analyze(self.directory)["legacy_comparison"]
        self.assertEqual(paired["legacy"]["compile_attempts"], 12_000)
        self.assertEqual(paired["main_candidate_upper_bound"]["units_per_legacy_attempt"], 10 / 12_000)
        self.assertEqual(paired["main_candidate_upper_bound"]["compile_code_share_of_legacy_compile_block"], 1020 / 12_000)
        struct.pack_into("<Q", raw, 32, 19_200_000)
        with self.assertRaisesRegex(ValueError, "timer frequency"):
            compare_final(read_snapshot(capture()), raw)
        sidecar.write_text(json.dumps({**metadata, "origin_sha256": "0" * 64}))
        with self.assertRaisesRegex(ValueError, "not paired"):
            analyze(self.directory)

    def test_refuses_stale_identity_and_counter_frequency(self):
        self.write("first", 2 * 10**9, 1)
        for change in ({"pid": 91}, {"wine_pid": 85}, {"fex_sha256": "b" * 64}, {"frequency": 1_000_000}):
            self.write("vfs3", 3 * 10**9, 2, **change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "identity|PID|frequency"):
                analyze(self.directory)

    def test_refuses_missing_stability_evidence_reverse_time_and_counter_regression(self):
        self.write("first", 2 * 10**9, 2)
        for when, count, reason, changes in (
            (3 * 10**9, 3, "attestation", {"stable_reads": 1}),
            (2 * 10**9, 3, "overlap", {}),
            (3 * 10**9, 1, "decreased", {}),
            (3 * 10**9, 3, "SHA-256", {"sha256": "a" * 64}),
        ):
            self.write("vfs3", when, count, **changes)
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                analyze(self.directory)


if __name__ == "__main__":
    unittest.main()
