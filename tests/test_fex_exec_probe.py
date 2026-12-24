import unittest

from scripts import fex_exec_probe as trial


class ExecProbeTest(unittest.TestCase):
    def test_same_guest_different_flags(self):
        control, candidate = map(trial.desktop, trial.MODES[:2])
        for mode in ("oryon-10x", "oryon-recycle"):
            self.assertEqual(trial.desktop(mode), candidate)
        self.assertEqual(candidate.replace(b" STRATOS_FEX_EXEC_PAGES=1", b""), control)
        self.assertIn(trial.FOLDER.encode(), control)
        self.assertIn(b"mapMergeShim=1", candidate)
        self.assertNotIn(b"FlightSimulator2024.exe", candidate)
        with self.assertRaises(ValueError):
            trial.desktop("unknown")

    def test_actual_partial_path_required(self):
        raw = trial.report.FORMAT.pack(*trial.report.expected())
        counts = dict(pid=300, dropped=0, causes=dict(debug_enter=8, debug_leave=8, debug_change=80,
                      ir_success=10, full_flush=0, private_full=0, other_flush=96))
        self.assertEqual(trial.assess("profile-causes", raw, counts)["changes"], 96)
        with self.assertRaises(ValueError):
            trial.assess("private-exec", raw, counts)
        for mode in ("oryon-10x", "oryon-recycle"):
            with self.assertRaises(ValueError):
                trial.assess(mode, raw, counts)
        counts["exec_pages"] = dict(partial=64)
        counts["causes"]["other_flush"] = 32
        for mode in trial.profile.EXEC_MODES:
            self.assertEqual(trial.assess(mode, raw, counts)["sum"], 605800)
        with self.assertRaises(ValueError):
            trial.assess("private-exec", raw[:-1], counts)
        for overrides in (dict(dropped=1), dict(exec_pages=dict(partial=64, link=1)),
                          dict(exec_pages=dict(partial=63)), dict(exec_pages={})):
            with self.assertRaises(ValueError):
                trial.assess("private-exec", raw, {**counts, **overrides})
