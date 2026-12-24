from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import foc_partial as partial


BASE = 0x140000000
MODULE = "focprobe.exe-1234567890123456"
CONFIG = "0123456789012345"
HALF_ENTRY = 0x1000
EXTRA_ENTRIES = tuple(range(0x2000, 0x2080))


def guest_log(result, *rvas, offline=False, main=False):
    lines = [f"FOCWIDE base={BASE:016x} result={result} variant=0"]
    if offline:
        lines.append(f"I 11 FEX AOT probe: config={CONFIG} module={MODULE} base={BASE:#x}")
    if main:
        lines.extend((
            "FEX main replay enabled",
            f"Loaded cache: {MODULE}",
            rf"I 11 FEX AOT probe: installed=1 base={BASE:#x} file=C:\foc\focprobe.exe",
        ))
    lines.extend(f"I 11 FEX AOT probe: jit rip={BASE + rva:#x}" for rva in rvas)
    return ("\n".join(lines) + "\n").encode()


class PartialReplayTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.transport = Mock()
        self.transport.codemap_snapshot.return_value = b"saved CodeMap"
        self.transport.read_cache.return_value = b"unchanged FXCC"
        self.logs = [
            guest_log(partial.FULL_RESULT, HALF_ENTRY, *EXTRA_ENTRIES),
            guest_log(partial.HALF_RESULT, HALF_ENTRY, offline=True),
            f"Successfully populated cache C:/foc/{MODULE}-{CONFIG} (1 blocks) via {MODULE}\n".encode(),
            guest_log(partial.HALF_RESULT, offline=True, main=True),
            guest_log(partial.FULL_RESULT, *EXTRA_ENTRIES, offline=True, main=True),
        ]

    def replay(self):
        self.transport.run.side_effect = [(0, log) for log in self.logs]
        with patch.object(partial, "inspect_cache", return_value={"entries": 1}):
            return partial.run_partial(self.transport, b"fixture", "build-id", Path(self.temporary.name))

    def test_reports_both_installed_and_jit_entries(self):
        stages = self.replay()["stages"]
        self.assertEqual(stages["main-half"]["jit"], 0)
        self.assertEqual(stages["main-full"]["jit_rvas"], list(EXTRA_ENTRIES))
        self.assertEqual(stages["main-full"]["offline_installed"], 1)
        self.assertEqual(stages["main-full"]["result"], partial.FULL_RESULT)
        self.assertTrue(stages["main-full"]["codemap_unchanged"])
        self.transport.put_probe.assert_called_once_with(b"fixture")
        self.transport.restore_pending_codemap.assert_called_once_with()

    def test_rejects_full_checksum_for_half_input(self):
        self.logs[1] = guest_log(partial.FULL_RESULT, HALF_ENTRY, offline=True)
        with self.assertRaisesRegex(ValueError, "capture-half: unexpected guest result"):
            self.replay()

    def test_rejects_jit_during_expected_full_hit_for_half_input(self):
        self.logs[3] = guest_log(partial.HALF_RESULT, HALF_ENTRY, offline=True, main=True)
        with self.assertRaisesRegex(ValueError, "main-half: unexpected JIT"):
            self.replay()

    def test_rejects_missing_fallback_address(self):
        self.logs[4] = guest_log(partial.FULL_RESULT, *EXTRA_ENTRIES[:-1], offline=True, main=True)
        with self.assertRaisesRegex(ValueError, "main-full: fallback JIT did not match"):
            self.replay()

    def test_rejects_cache_rewrite_during_replay(self):
        self.transport.read_cache.side_effect = [b"baseline FXCC", b"changed FXCC"]
        with self.assertRaisesRegex(ValueError, "main-half: read-only replay changed"):
            self.replay()

    def test_rejects_codemap_rewrite_during_replay(self):
        self.transport.codemap_snapshot.side_effect = [b"original", b"original", b"changed"]
        with self.assertRaisesRegex(ValueError, "main-half: read-only replay changed"):
            self.replay()


if __name__ == "__main__":
    unittest.main()
