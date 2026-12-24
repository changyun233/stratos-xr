import unittest

from scripts import boot_stage_hotspots as hotspots


class StageHotspotsTest(unittest.TestCase):
    def test_phase_requires_trace_before_verified_start_observation(self):
        self.assertEqual(hotspots.classify({"phase": "vfs4", "age_s": [95, 100]}, 315), "vfs4")
        self.assertEqual(hotspots.classify({"phase": "post_vfs4", "age_s": [260, 265]}, 315), "world_loading")
        self.assertIsNone(hotspots.classify({"phase": "post_vfs4", "age_s": [314, 315]}, 315))
        self.assertIsNone(hotspots.classify({"phase": "vfs4", "age_s": [314, 316]}, 315))
        self.assertIsNone(hotspots.classify({"phase": "unknown_or_transition", "age_s": [95, 100]}, 315))

    def test_stream_denominators_and_repeated_modules(self):
        def window(total, ir_samples, modules):
            sample = {"event": "cpu-cycles", "role": "main", "total": total,
                      "fex_buffer": ir_samples, "anonymous": 0, "named": total - ir_samples, "missing": 0,
                      "ir": {"LOADMEM": ir_samples}, "top8_ir": {"LOADMEM": ir_samples}}
            return ("vfs4", {"trace": "sample.pftrace", "age_s": [0, 1], "samples": [sample]},
                    [{"event": "cpu-cycles", "role": "main", "path": name, "n": n} for name, n in modules],
                    [{"state": "Running", "n": 22}])

        report = hotspots.summarize([
            window(10, 5, [("/a/game.exe", 2), ("/b/game.exe", 3)]),
            window(30, 20, [("/a/game.exe", 10)]),
        ], 1)
        vfs = report["vfs4"]
        self.assertEqual(vfs["main_thread_state_ns"], {"Running": 44})
        stream = vfs["streams"][0]
        self.assertEqual(stream["total_samples"], 40)
        self.assertEqual(stream["ir"], [{"name": "LOADMEM", "samples": 25, "share_pct": 62.5, "windows": 2}])
        self.assertEqual(stream["module"], [{"name": "game.exe", "samples": 15, "share_pct": 37.5, "windows": 2}])
        self.assertEqual(report["world_loading"]["windows"], [])


if __name__ == "__main__":
    unittest.main()
