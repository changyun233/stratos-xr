import struct
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import jit_scope_trial as trial, xr_direct
from test_jit_origin import capture
from test_jit_scope import fixture
from test_run_jit_origin_probe_device import legacy


def records(*, final, period=64):
    scope = bytearray(fixture(final=final))
    struct.pack_into("<Q", scope, 16, 84)
    struct.pack_into("<Q", scope, 24, 24_000_000)
    struct.pack_into("<Q", scope, 80, period)
    origin = capture(final=final)
    profile = legacy()
    if final:
        return bytes(scope), origin, profile
    marker = profile[40:48]
    return bytes(scope), bytes(scope), origin, origin, marker, profile, marker


class ScopeTrialTest(unittest.TestCase):
    def test_live_and_final_bundle_match_process_and_paired_clock(self):
        confirmed = trial._records(b"".join(records(final=False)), 84, final=False)
        self.assertEqual([len(data) for data in confirmed], [4096, 4096, 65536])
        self.assertEqual(trial._records(b"".join(records(final=True)), 84, final=True)[2], legacy())
        for packet, pid, final in (
            (records(final=False), 85, False),
            (records(final=False, period=1), 84, False),
            (records(final=False)[:-1] + (b"\0" * 8,), 84, False),
            (records(final=True), 84, False),
        ):
            with self.subTest(pid=pid, final=final), self.assertRaises(ValueError):
                trial._records(b"".join(packet), pid, final=final)

    def test_archive_preserves_unfinalized_game_even_after_exit_zero(self):
        previous = {
            **dict.fromkeys(trial.trial.BOOT_FIELDS, "same"),
            "sha256": "a" * 64, "scope_sha256": "a" * 64, "wine_pid": 84,
            "fex_sha256": trial.PIN, "finalized": False, "stable_reads": 2, "legacy_epoch_stable": True,
        }
        proof = "close=requested\ngame-wine-pid=84\ngame-exit=0\n"
        live = records(final=False)
        previous_scope, _, previous_origin, _, _, previous_legacy, _ = live
        with patch.object(trial.fex, "private", return_value=previous_scope + previous_origin + previous_legacy) as read,                 patch.object(trial, "_publish") as publish, patch.object(trial, "restore") as restore:
            with self.assertRaisesRegex(ValueError, "idle-writer"):
                trial.archive(["unused"], previous, previous, 84, proof, Path("unused.bin"))
        read.assert_called_once()
        publish.assert_not_called()
        restore.assert_not_called()

    def test_scope_is_separate_from_existing_origin_and_strictly_opt_in(self):
        self.assertNotEqual(trial.DEPLOYMENT.name, "jit-origin")
        self.assertNotEqual(trial.DEPLOYMENT.counter_file, trial.trial.COUNTERS)
        self.assertEqual(trial.DEPLOYMENT.peer_file, trial.trial.COUNTERS)
        self.assertNotIn("STRATOS_FEX_JIT_SCOPE", trial.trial.ENV)
        self.assertTrue(xr_direct.parse_args(["--game-webview", "--jit-scope"]).jit_scope)
        for args in (["--jit-scope"], ["--game-webview", "--jit-scope", "--jit-origin"],
                     ["--game-webview", "--jit-scope", "--mf-pool"]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                xr_direct.parse_args(args)
