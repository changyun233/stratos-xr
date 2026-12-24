import io
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts import record_boot_profile as capture


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "boot.pftrace"
        self.id = capture.pico_boot.Identity(88, 200, 100, "27379955")
        self.now = capture.boot_compare.Bounds(3000000000, 3009999999)
        self.after = capture.boot_compare.Bounds(8000000000, 8009999999)
        self.run = capture.pico_boot.boot_record(capture.pico_boot.observe(self.id, self.now), "warm")

    def test_miss_events_are_independent_and_opt_in(self):
        default = capture.config(99, True)
        events = capture.config(99, True, misses=True)
        self.assertEqual(default.replace("HW_CPU_CYCLES", "HW_CACHE_MISSES")
                         .replace("HW_INSTRUCTIONS", "HW_BRANCH_MISSES"), events)
        self.assertEqual(events.count("HW_CACHE_MISSES"), 1)
        self.assertEqual(events.count("HW_BRANCH_MISSES"), 1)

    def test_separate_leaders_and_targets(self):
        for arg in (0, True, -1, "9", 2**31):
            with self.assertRaises(ValueError):
                capture.config(arg, False)
        text = capture.config(99, False)
        self.assertEqual(text.count("target_pid: 99 "), 2)
        self.assertNotIn("followers", text)
        self.assertNotIn("linux.ftrace", text)
        self.assertEqual(text.count("counter: HW_"), 2)
        self.assertIn("target_buffer: 1", capture.config(99, True))

    def test_memory_requires_sched_before_io(self):
        with self.assertRaisesRegex(ValueError, "--memory requires --sched"):
            capture.config(99, False, memory=True)
        argv = ["record_boot_profile.py", "missing.json", str(self.out), "--memory"]
        with patch.object(capture.sys, "argv", argv), patch.object(capture.sys, "stderr", io.StringIO()) as err, \
             patch.object(capture, "record") as record, self.assertRaises(SystemExit) as exc:
            capture.main()
        self.assertEqual(exc.exception.code, 2)
        self.assertIn("--memory requires --sched", err.getvalue())
        record.assert_not_called()
        self.assertFalse(list(self.out.parent.iterdir()))

    def test_component_roles_require_sched_and_local_build_before_io(self):
        with patch.object(capture, "verify") as verify:
            for sched in (False, True):
                with self.assertRaisesRegex(ValueError, "--component-roles requires"):
                    capture.record([], self.run, self.out, sched, component_roles=True)
        verify.assert_not_called()
        self.assertFalse(list(self.out.parent.iterdir()))

    def test_component_snapshot_only_accepts_public_names_and_numeric_identity(self):
        with patch.object(capture.pico_boot, "shell", return_value=b"com.picoxr.systemui 51 72\n") as shell:
            self.assertEqual(capture.component_snapshot([]), {"com.picoxr.systemui": (51, 72)})
        command = shell.call_args.args[1]
        self.assertIn('pidof "$name"', command)
        self.assertNotIn("/cmdline", command)
        self.assertNotIn("/environ", command)
        self.assertNotIn("ps -A", command)
        for data in (b"private.name 51 72\n", b"surfaceflinger 51 nope\n",
                     b"surfaceflinger 51 72\nsurfaceflinger 52 73\n"):
            with patch.object(capture.pico_boot, "shell", return_value=data):
                self.assertEqual(capture.component_snapshot([]), {})

    def test_stable_component_roles_drop_restarts_missing_names_and_aliases(self):
        before = {
            "com.picoxr.systemui": (51, 700), "com.picoxr.launcher": (52, 701),
            "surfaceflinger": (53, 702), "media.codec": (54, 703),
            "media.swcodec": (54, 703), "system_server": (55, 706), "winedevice.exe": (88, 709),
        }
        after = {
            "com.picoxr.systemui": (51, 700), "com.picoxr.launcher": (52, 999),
            "surfaceflinger": (53, 702), "media.codec": (54, 703),
            "winedevice.exe": (88, 709),
        }
        self.assertEqual(capture.stable_component_roles(before, after, 88), [
            {"pid": 51, "role": "external_pico_system"},
            {"pid": 53, "role": "external_media_compositor"},
        ])

    def test_opt_in_collects_only_local_roles_and_leaves_perfetto_config_unchanged(self):
        observations = [{"surfaceflinger": (51, 700)}] * 2
        args = ["record_boot_profile.py", "boot.json", str(self.out), "--serial", "test",
                "--sched", "--component-roles"]
        trace = b"x" * 8192
        with patch.object(capture, "LOCAL_BUILD", self.out.parent), \
             patch.object(capture.sys, "argv", args), \
             patch.object(capture.sys, "stdout", io.StringIO()) as stdout, \
             patch.object(capture.sys, "stderr", io.StringIO()), \
             patch.object(capture.boot_compare, "load_json", return_value=self.run), \
             patch.object(capture, "verify", side_effect=[vars(self.now), vars(self.after)]), \
             patch.object(capture, "component_snapshot", side_effect=observations) as snapshot, \
             patch.object(capture.subprocess, "run") as run:
            run.return_value.stdout = trace
            capture.main()
        self.assertEqual(snapshot.call_count, 2)
        self.assertEqual(run.call_args.kwargs["input"], capture.config(88, True).encode())
        sidecar = json.loads(self.out.with_suffix(".capture.json").read_text())
        self.assertEqual(sidecar["public_component_roles"], {
            "version": 1, "trace_sha256": hashlib.sha256(trace).hexdigest(),
            "roles": [{"pid": 51, "role": "external_media_compositor"}],
        })
        self.assertNotIn("public_component_roles", stdout.getvalue())

    def test_memory_sources_isolated_from_pmu(self):
        pmu = capture.config(99, False)
        sched = capture.config(99, True)
        for text in (pmu, sched):
            self.assertNotIn("linux.sys_stats", text)
            self.assertNotIn("vmscan/", text)
        text = capture.config(99, True, memory=True)
        self.assertTrue(text.startswith(pmu))
        self.assertEqual(text.count("buffers {"), 2)
        self.assertEqual(text.count("target_buffer: 0"), 2)
        self.assertEqual(text.count("target_buffer: 1"), 2)
        extra = text[len(pmu):]
        self.assertEqual(extra.count('name: "linux.ftrace"'), 1)
        self.assertEqual(extra.count('name: "linux.sys_stats"'), 1)
        ftrace, counters = extra.split('name: "linux.sys_stats"')
        for event in ("sched/sched_switch", "sched/sched_waking", "power/cpu_frequency",
                      "vmscan/mm_vmscan_direct_reclaim_begin", "vmscan/mm_vmscan_direct_reclaim_end"):
            self.assertEqual(ftrace.count(f'ftrace_events: "{event}"'), 1)
        self.assertIn("compact_sched { enabled: true }", ftrace)
        for field in ("psi_period_ms", "cpufreq_period_ms"):
            self.assertIn(f"{field}: 250", counters)
        self.assertNotIn("devfreq", text)

    def test_memory_cli_records_requested_config(self):
        argv = ["record_boot_profile.py", "boot.json", str(self.out), "--serial", "test", "--sched", "--memory"]
        with patch.object(capture.sys, "argv", argv), patch.object(capture.os, "umask"), \
             patch.object(capture.sys, "stdout", io.StringIO()), patch.object(capture.sys, "stderr", io.StringIO()), \
             patch.object(capture.boot_compare, "load_json", return_value=self.run), \
             patch.object(capture.pico_boot, "read_identity", return_value=self.id), \
             patch.object(capture.pico_boot, "read_clock", side_effect=[self.now, self.after]), \
             patch.object(capture.pico_boot, "shell", return_value=b"1") as shell, \
             patch.object(capture.subprocess, "run") as run:
            run.return_value.stdout = b"x" * 8192
            capture.main()
        self.assertEqual(shell.call_count, 2)
        run.assert_called_once()
        expected = capture.config(self.run["pid"], True, memory=True)
        self.assertEqual(run.call_args.kwargs["input"], expected.encode())
        self.assertEqual(self.out.with_suffix(".pbtxt").read_text(), expected)
        sidecar = json.loads(self.out.with_suffix(".capture.json").read_text())
        self.assertTrue(sidecar["sched"] and sidecar["memory"])

    def test_changes_rejected(self):
        with patch.object(capture.pico_boot, "read_identity", return_value=self.id), \
             patch.object(capture.pico_boot, "read_clock", return_value=self.now), \
             patch.object(capture.pico_boot, "shell", return_value=b"0\n"):
            with self.assertRaisesRegex(ValueError, "policy"):
                capture.verify([], self.run)
            for key in ("pid", "start_ticks", "build_id", "clock", "process_created"):
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "mismatch"):
                    capture.verify([], dict(self.run, **{key: None}))

    def test_success_and_no_overwrite(self):
        with patch.object(capture.pico_boot, "read_identity", return_value=self.id), \
             patch.object(capture.pico_boot, "read_clock", side_effect=[self.now, self.after]), \
             patch.object(capture.pico_boot, "shell", return_value=b"1\n"), \
             patch.object(capture.subprocess, "run") as run:
            run.return_value.stdout = b"x" * 8192
            self.assertEqual(capture.record(["adb"], self.run, self.out, True)["bytes"], 8192)
            self.assertTrue(self.out.with_suffix(".capture.json").is_file())
            metadata = json.loads(self.out.with_suffix(".capture.json").read_text())
            self.assertNotIn("memory", metadata)
            self.assertNotIn("public_component_roles", metadata)
            with self.assertRaises(FileExistsError):
                capture.record(["adb"], self.run, self.out, True)
            run.assert_called_once()

    def test_no_empty_export(self):
        with patch.object(capture.pico_boot, "read_identity", return_value=self.id), \
             patch.object(capture.pico_boot, "read_clock", side_effect=[self.now, self.after]), \
             patch.object(capture.pico_boot, "shell", return_value=b"1"), \
             patch.object(capture.subprocess, "run") as run:
            run.return_value.stdout = b"x" * 730
            with self.assertRaisesRegex(ValueError, "substantial"):
                capture.record(["adb"], self.run, self.out, False)
            self.assertFalse(self.out.exists())

    def test_jit_snapshot_order_and_guard(self):
        events = []
        def snapshot(adb, record, pid, path, mode):
            self.assertEqual((pid, mode), (436, "oryon-jit"))
            events.append(path.stem)
        with patch.object(capture.fex_profile_device, "capture", side_effect=snapshot), \
             patch.object(capture.pico_boot, "read_identity", return_value=self.id), \
             patch.object(capture.pico_boot, "read_clock", side_effect=[self.now, self.after]), \
             patch.object(capture.pico_boot, "shell", return_value=b"1"), \
             patch.object(capture.subprocess, "run") as run:
            run.return_value.stdout = b"x" * 8192
            with self.assertRaises(ValueError):
                capture.record(["adb"], self.run, self.out, False, jit_wine_pid=436)
            capture.record(["adb"], self.run, self.out, True, jit_wine_pid=436)
            self.assertEqual(events, [self.out.stem + "-pre", self.out.stem + "-post"])
            run.assert_called_once()
