import hashlib
from collections import Counter
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from scripts import foc_probe as probe
from scripts import foc_timing as timing
from scripts.run_foc_host import HostTransport

VERSION = "12" * 20
MODULE = "focprobe.exe-" + "a" * 16
CONFIG = "b" * 16
CACHE = MODULE + "-" + CONFIG
GUEST = "FOCPROBE base=0000000140000000 result=3724d3134dad75ff variant=0\n"
WIDE = "FOCWIDE base=0000000140000000 result=fdb9a64370ceffdf variant=0\n"
LARGE = "FOCLARGE base=0000000140000000 result=e273cbb185a828c1 variant=0\n"
JITS = "I 20 FEX AOT probe: jit rip=0x140001000\nI 20 FEX AOT probe: jit rip=0x140001100\n"
DISK = JITS.replace("jit", "disk-installed")
ID = f"I 20 FEX AOT probe: config={CONFIG} module={MODULE} base=0x140000000\n"
HIT = (ID + f"I 20 Loaded cache: {MODULE}\n"
       + "I 20 FEX AOT probe: installed=8 base=0x140000000 file=\\??\\c:\\foc\\focprobe.exe\n")
MAIN_MARKER = "I 20 FEX main replay enabled\n"


class Transport:
    def __init__(self):
        self.queued = [
            (1, "Usage: FEXOfflineCompiler64.exe <command>\nprocess-all --main-only\n"),
            (0, JITS + GUEST), (0, JITS + GUEST), (0, DISK + GUEST), (0, ID + JITS + GUEST),
            (0, f"Successfully populated cache C:\\foc\\data\\cache/{CACHE} (2 blocks) via {MODULE}\r\n"),
            (0, HIT + GUEST), (0, HIT + "successfully validated cache\n" + GUEST),
            (0, ID.replace(CONFIG, "e"*16) + JITS + GUEST),
            (0, ID.replace(MODULE, "focprobe.exe-" + "c"*16) + JITS + GUEST.replace("variant=0", "variant=1")),
            (1, "Mapped PE does not match code map: focprobe.exe\n"),
            (0, HIT + GUEST),
        ]
        self.placed = []
        self.calls = []
        self.timed = []
        self.reads = []
        self.snapshots = []

    def put_probe(self, data):
        self.placed.append(data)

    def run(self, args, env):
        self.calls.append((args, env))
        status, output = self.queued.pop(0)
        return status, output.encode()

    def read_cache(self, filename):
        self.reads.append(filename)
        return b"sample"

    def timed_probe(self, env):
        self.timed.append(env)
        duration = 30 if env["FEX_DISKCACHE"] == "1" else 20 if env["FEX_ENABLECODECACHINGWIP"] == "1" else 40
        if env.get(probe._MAIN_FLAG) == "1":
            duration = 18
        return 0, WIDE.encode(), duration * 1_000_000

    def codemap_snapshot(self):
        return self.snapshots.pop(0) if self.snapshots else b"unchanged"


def make_pe(dll=False):
    image = bytearray(512)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 60, 128)
    image[64:81] = b"Wine builtin DLL\0"
    image[128:134] = b"PE\0\0\x64\x86"
    struct.pack_into("<HH", image, 150, 0x2002 if dll else 2, 0x20B)
    struct.pack_into("<I", image, 208, 24576)
    image[300:320] = bytes.fromhex(VERSION)
    return bytes(image)


class FocProbeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.transport = Transport()

    def series(self, *, main=False):
        payloads = {"original": b"0", "changed": b"1"}
        if main:
            payloads[probe._DLL] = probe._MAIN_FLAG.encode()
            self.transport.queued.extend([
                (0, MAIN_MARKER + HIT + GUEST),
                (0, MAIN_MARKER + HIT + "successfully validated cache\n" + GUEST),
                (0, MAIN_MARKER + ID.replace(CONFIG, "e"*16) + JITS + GUEST),
                (0, MAIN_MARKER + ID.replace(MODULE, "focprobe.exe-" + "c"*16)
                 + JITS + GUEST.replace("variant=0", "variant=1")),
            ])
        with patch.object(probe, "inspect_cache", return_value={"entries": 8, "relocations": 22}) as check:
            report = probe.run_series(self.transport, payloads, VERSION, self.root)
            check.assert_called_once_with(b"sample", VERSION)
            return report

    def test_checks_pair_identity_and_same_metadata_guests(self):
        pair = self.root / "fexbuild"
        (pair / "Bin").mkdir(parents=True)
        (pair / "CMakeCache.txt").write_text(f"OVERRIDE_HASH:STRING={VERSION}\n")
        (pair / "Bin" / probe._DLL).write_bytes(make_pe(True))
        compiler = pair / "Bin" / probe._COMPILER
        compiler.write_bytes(make_pe())
        for guest, suffix in (("original", b"a"), ("changed", b"b")):
            (self.root / guest).mkdir()
            (self.root / guest / "focprobe.exe").write_bytes(make_pe() + GUEST.encode() + suffix)
        with patch.object(probe, "_FIXTURES", self.root):
            inputs, digest = probe.read_inputs(self.root)
            self.assertEqual(digest, VERSION)
            self.assertNotEqual(inputs["original"], inputs["changed"])
            for bad in (make_pe().replace(bytes.fromhex(VERSION), bytes(20)),
                        make_pe().replace(b"Wine", b"Fake"), make_pe(True), bytes(64)):
                compiler.write_bytes(bad)
                with self.assertRaises(ValueError):
                    probe.read_inputs(self.root)
            compiler.write_bytes(make_pe())
            variant = bytearray(inputs["changed"])
            struct.pack_into("<I", variant, 208, 32768)
            (self.root / "changed/focprobe.exe").write_bytes(variant)
            with self.assertRaisesRegex(ValueError, "SizeOfImage"):
                probe.read_inputs(self.root)

    def test_entire_series_isolates_caches_and_restores_image(self):
        report = self.series()
        self.assertFalse(self.transport.queued)
        self.assertEqual(self.transport.placed, [b"0", b"1", b"0"])
        self.assertEqual(self.transport.reads, [CACHE, CACHE])
        self.assertEqual(report["cache"]["sha256"], hashlib.sha256(b"sample").hexdigest())
        self.assertEqual(report["stages"]["disk-warm"]["disk_installed"], 2)
        self.assertEqual(report["stages"]["replay"]["offline_installed"], 8)
        self.assertEqual(report["stages"]["restored"]["jit"], 0)
        self.assertEqual(report["stages"]["image-miss"]["variant"], 1)
        self.assertEqual(len(list(self.root.glob("*.log"))), 12)
        for _, env in self.transport.calls:
            self.assertFalse(env["FEX_DISKCACHE"] == env["FEX_ENABLECODECACHINGWIP"] == "1")
            self.assertEqual(env["FEX_TSOENABLED"], "1")
            self.assertEqual(env["FEX_MEMCPYSETTSOENABLED"], "1")
            self.assertEqual(env["FEX_VECTORTSOENABLED"], "1")
            self.assertEqual(env["FEX_HALFBARRIERTSOENABLED"], "0")

    def test_partial_disk_warmup_preserves_jit_and_full_rva_evidence(self):
        self.transport.queued.insert(3, (0, JITS.replace("jit", "disk-installed", 1) + GUEST))
        report = self.series()
        self.assertEqual(report["stages"]["disk-warm"]["jit_rvas"], [0x1100])
        self.assertEqual(report["stages"]["disk-warm"]["disk_installed"], 1)
        self.assertEqual(report["stages"]["disk-warm-2"]["disk_installed"], 2)

    def test_fallback_rejects_old_image_and_still_restores(self):
        self.transport.queued[10] = (1, "could not open input\n")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.series()
        self.assertEqual(self.transport.placed[-1], b"0")

    def test_offline_hit_requires_complete_matching_evidence(self):
        valid = HIT + GUEST
        for invalid in (valid + JITS, valid + DISK, valid + GUEST, valid.replace("installed=8", "installed=7"),
                        valid.replace("140000000 file", "100200000 file"),
                        valid.replace("3724d3", "3724d4"), valid.replace("Loaded cache", "Opened cache"),
                        valid + "successfully validated cache\n", ID + GUEST):
            with self.subTest(log=invalid), self.assertRaises(ValueError):
                probe._check_guest(invalid, "replay", "offline", offline=True, variant=0, cache_entries=8)

    def test_rejects_false_success_and_bad_coverage(self):
        self.transport.queued[3] = (0, DISK.replace("1100", "1300") + GUEST)
        with self.assertRaisesRegex(ValueError, "entry points"):
            self.series()

    def test_main_replay_hits_and_both_fallbacks_preserve_codemap(self):
        self.transport.snapshots = [b"unchanged"] * 4
        report = self.series(main=True)
        self.assertTrue(report["main_replay_supported"])
        self.assertFalse(self.transport.snapshots)
        self.assertEqual(self.transport.placed, [b"0", b"1", b"0", b"1", b"0"])
        self.assertEqual(report["stages"]["main-replay"]["offline_installed"], 8)
        self.assertEqual(report["stages"]["main-validate"]["offline_installed"], 8)
        self.assertTrue(report["stages"]["main-validate"]["codemap_unchanged"])
        self.assertEqual(report["stages"]["main-config-miss"]["rvas"], [0x1000, 0x1100])
        self.assertEqual(report["stages"]["main-image-miss"]["variant"], 1)
        self.assertTrue(all(report["stages"][label]["codemap_unchanged"] for label
                            in ("main-replay", "main-config-miss", "main-image-miss")))
        for _, env in self.transport.calls[-3:]:
            self.assertEqual(env[probe._MAIN_FLAG], "1")
            self.assertEqual(env["FEX_ENABLECODECACHINGWIP"], "1")

    def test_main_replay_rejects_changed_snapshot_and_restores_guest(self):
        self.transport.snapshots = [b"original"] * 4 + [b"altered"]
        with self.assertRaisesRegex(ValueError, "main-image-miss.*changed the code map"):
            self.series(main=True)
        self.assertEqual(self.transport.placed[-1], b"0")

    def test_main_replay_marker_must_match_mode(self):
        with self.assertRaisesRegex(ValueError, "main-only replay marker"):
            probe._check_guest(HIT + GUEST, "main-replay", "offline",
                               offline=True, variant=0, cache_entries=8, main=True)
        with self.assertRaisesRegex(ValueError, "main-only replay marker"):
            probe._check_guest(MAIN_MARKER + HIT + GUEST, "replay", "offline",
                               offline=True, variant=0, cache_entries=8)

    def test_large_probe_requires_its_own_label_and_checksum(self):
        info = probe._check_guest(JITS + LARGE, "jit", "jit", offline=False, variant=0,
                                  cache_entries=None, large=True)
        self.assertEqual(info["rvas"], [0x1000, 0x1100])
        with self.assertRaisesRegex(ValueError, "FOCLARGE"):
            probe._check_guest(JITS + WIDE, "jit", "jit", offline=False, variant=0,
                               cache_entries=None, large=True)
        with self.assertRaisesRegex(ValueError, "one FOC fixture"):
            probe.probe_identity(wide=True, large=True)

    def test_host_snapshot_tracks_bin_paths_and_contents_only(self):
        transport = HostTransport(Path("unused"), self.root, Path("unused"), timeout=1)
        self.assertEqual(transport.codemap_snapshot(), b"")
        directory = transport.foc_dir / "data/codemap/ready"
        directory.mkdir(parents=True)
        (directory / "a.bin").write_bytes(b"fixture")
        snapshot = transport.codemap_snapshot()
        self.assertIn(b"ready/a.bin", snapshot)
        (directory / "temp.log").write_bytes(b"untracked")
        self.assertEqual(transport.codemap_snapshot(), snapshot)
        (directory / "a.bin").write_bytes(b"changed")
        self.assertNotEqual(transport.codemap_snapshot(), snapshot)
        (directory / "b.bin").symlink_to("a.bin")
        with self.assertRaisesRegex(ValueError, "regular file"):
            transport.codemap_snapshot()

    def test_timing_orders_and_warm_recheck(self):
        report = self.series()
        report["wide"] = True
        self.transport.queued = [(0, DISK + WIDE), (0, HIT + WIDE)]
        result = timing.measure(self.transport, report, self.root)
        self.assertEqual(len(self.transport.timed), 39)
        self.assertEqual(result["median_ms"], {"jit": 40, "disk": 30, "offline": 20})
        self.assertEqual(result["offline_vs"]["disk"]["median_paired_speedup"], 1.5)
        self.assertEqual(result["offline_vs"]["disk"]["wins"], 12)
        for env in self.transport.timed:
            self.assertEqual(env["STRATOS_FEX_AOT_PROBE"], "0")
            self.assertEqual(env["FEX_SILENTLOG"], "1")
        self.assertFalse(self.transport.queued)

    def test_timing_refuses_missing_or_invalid_data(self):
        rows = [dict.fromkeys(order, 1) for order in timing._ORDERS]
        for invalid in (rows[:-1], rows[1:] + rows[:1], [{**rows[0], "disk": -1}, *rows[1:]]):
            with self.assertRaises(ValueError):
                timing.summarize(invalid)
        with self.assertRaisesRegex(ValueError, "wide"):
            timing.measure(self.transport, {"wide": False}, self.root)

    def test_four_modes_have_balanced_positions_pairs_and_verified_postchecks(self):
        report = self.series(main=True)
        report["wide"] = True
        self.transport.queued = [(0, DISK + WIDE), (0, HIT + WIDE), (0, MAIN_MARKER + HIT + WIDE)]
        result = timing.measure(self.transport, report, self.root)
        self.assertEqual(len(self.transport.timed), 52)
        self.assertEqual(result["median_ms"], {"jit": 40, "disk": 30, "offline": 20, "main": 18})
        self.assertEqual(result["main_vs"]["offline"], {
            "median_paired_speedup": 20 / 18, "median_ms_saved": 2, "wins": 12,
        })
        self.assertTrue(result["post"]["main"]["codemap_unchanged"])
        self.assertFalse(self.transport.queued)
        orders = [tuple(mode for mode, _ in row) for row in result["runs_ns"]]
        self.assertEqual(len(set(orders)), 4)
        for position in zip(*orders):
            self.assertEqual(Counter(position), dict.fromkeys(timing._MAIN_MODES, 3))
        self.assertEqual(Counter(pair for order in orders for pair in zip(order, order[1:])),
                         {(a, b): 3 for a in timing._MAIN_MODES for b in timing._MAIN_MODES if a != b})


if __name__ == "__main__":
    unittest.main()
