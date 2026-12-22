import unittest
from unittest.mock import patch

from scripts import fex_collect_probe as probe


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.words = probe.reference()

    def test_reference_and_report(self):
        self.assertEqual(sum(self.words), 112463851010)
        self.assertEqual(len(set(self.words)), 48)
        packet = probe.REPORT.pack(0x58454653, 1, 1, 340, 12, 4, 16384, 0, 10**7, 400000, *self.words)
        self.assertEqual(probe.verify(packet, True)["elapsed_ms"], 40.0)
        for bad in (packet[:-1], packet + b"x", packet[:-1] + bytes([packet[-1] ^ 1])):
            with self.assertRaises(ValueError):
                probe.verify(bad, True)
        with self.assertRaises(ValueError):
            probe.verify(packet, False)

    def test_only_the_gate_changes(self):
        off, on = probe.shortcut(False), probe.shortcut(True)
        self.assertIn(b"FEX_RPMALLOC_EXIT_COLLECT=0", off)
        self.assertEqual(off.replace(b"EXIT_COLLECT=0", b"EXIT_COLLECT=1"), on)
        self.assertIn(b"StratosFexCollectProbe.exe", off)
        self.assertNotIn(b"SteamAppId", off)

    def test_profile_is_separate(self):
        entry = probe.shortcut(False, profile=True)
        self.assertIn(b"StratosFexProfileProbe.exe", entry)
        self.assertIn(b"STRATOS_FEX_PROFILE_STATS=1", entry)
        self.assertIn(b"FEX_RPMALLOC_EXIT_COLLECT=0", entry)
        self.assertNotIn(b"STRATOS_FEX_PROFILE_STATS", probe.shortcut(False))
        with self.assertRaises(ValueError):
            probe.shortcut(True, profile=True)

    def test_numeric_page(self):
        def sample(*counts):
            return probe.STATS.pack(b"FXEXIT01", 1, *counts).ljust(4096, b"\0")

        idle = sample(1, 49, 0, 0, 0, 0, 0)
        active = sample(2, 50, 2, 4, 8192, 4096, 4096)
        self.assertEqual(probe.decode_counters(idle, False)["eligible_exits"], 49)
        self.assertEqual(probe.decode_counters(active, True)["failed_bytes"], 4096)
        for bad in (idle, active[:-1], active[:-1] + b"1", sample(2, 2, 3, 3, 0, 0, 0),
                    sample(2, 2, 0, 2, 0, 0, 0), sample(2, 2, 1, 2, 4096, 4096, 4096)):
            with self.assertRaises(ValueError):
                probe.decode_counters(bad, True)
        with self.assertRaises(ValueError):
            probe.decode_counters(sample(1, 1, 1, 1, 0, 0, 0), False)

    def test_output_names(self):
        with patch.object(probe, "read_only", return_value=(
            b"worker-test-0000005dcef1d244.bin\nworker-test-x.bin\n"
            b"window-fex-collect-123-456789.bin\nwindow-fex-collect-124-foo.bin\n../unexpected\n"
        )):
            self.assertEqual(probe.names(), {"worker-test-0000005dcef1d244.bin", "window-fex-collect-123-456789.bin"})
