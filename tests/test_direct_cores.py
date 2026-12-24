import unittest
from unittest.mock import Mock, patch

from scripts import direct_cores as cores, xr_direct as xr


class DebugCoresTest(unittest.TestCase):
    def setUp(self):
        self.p = Mock(id=4, adb=["adb"])
        self.entry = "test.desktop"
        self.data = xr.phase1.shortcut(4, False, host="StratosLight.exe").decode()
        self.p.private.side_effect = lambda cmd: "123" if ".pid" in cmd else self.p.put.call_args.args[1].decode().strip()

    def launch(self, callback, sample=False):
        return cores.launch(self.p, self.entry, self.data, callback, xr.apply_desktop_env, sample=sample)

    def test_modes(self):
        self.assertIsNone(xr.parse_args(["--game-webview"]).adb_cores)
        self.assertEqual(xr.parse_args(["--adb-cores", "all"]).adb_cores, "all")
        self.assertEqual(xr.parse_args(["--game-webview", "--adb-cores", "prime"]).adb_cores, "prime")
        self.assertEqual(xr.parse_args(["--game-webview", "--adb-cores", "turbo"]).adb_cores, "turbo")
        for mode in ("prime", "turbo"):
            for args in ([], ["--game"], ["--game-webview", "--boot-prime"]):
                with self.assertRaises(SystemExit):
                    xr.parse_args([*args, "--adb-cores", mode])

    @patch("scripts.direct_cores.subprocess.Popen")
    def test_turbo_mode_partitions_threads(self, popen):
        self.p.as_app.side_effect = lambda cmd: cmd
        with patch.object(cores.Path, "is_file", return_value=False), \
                patch.object(cores.Path, "read_bytes", return_value=b"native"), \
                patch.object(cores.subprocess, "run") as build:
            _, token, _ = cores.launch(self.p, self.entry, self.data, lambda: None,
                                       xr.apply_desktop_env, mode="turbo")
        build.assert_called_once()
        self.p.put.assert_any_call(f"files/imagefs/home/xuser-4/prime-{token}.scheduler", b"native")
        cmd = popen.call_args.args[0][-1]
        self.assertIn(f'"$d.scheduler" {token} /system/bin/env -i', cmd)
        self.assertIn(f"STRATOS_ADB_RUN={token}", cmd)
        self.assertNotIn("taskset", cmd)
        with self.assertRaises(ValueError):
            cores.launch(self.p, self.entry, self.data, lambda: None, xr.apply_desktop_env, sample=True, mode="turbo")

    @patch("scripts.direct_cores.subprocess.Popen")
    def test_temporary_override(self, popen):
        for sample in (False, True):
            if sample:
                self.data = xr.phase1.shortcut(4, False, host=r"vr\direct\hello_xr.exe").decode()
            self.p.as_app.side_effect = lambda cmd: cmd
            self.launch(lambda: self.assertIn(b"GUEST_PROGRAM_LAUNCHER_COMMAND=", self.p.put.call_args.args[1]), sample)
            self.p.put.assert_called_with(self.entry, self.data.encode())
            cmd = popen.call_args.args[0][-1]
            self.assertIn("hello_xr.exe" if sample else "StratosLight.exe", cmd)
            self.assertIn("/proc/123/environ", cmd)
            self.assertNotIn("taskset", cmd)

    def test_restore_on_failure(self):
        with self.assertRaises(RuntimeError):
            self.launch(Mock(side_effect=RuntimeError))
        self.p.put.assert_called_with(self.entry, self.data.encode())

    def test_foreign_launch(self):
        self.data = self.data.replace("StratosLight.exe", "other.exe")
        with self.assertRaises(ValueError):
            self.launch(Mock())
        self.p.put.assert_not_called()

    def test_pin_main_only(self):
        self.p.private.side_effect = None
        identity = Mock(pid=123, start_ticks=456)
        with self.assertRaises(ValueError):
            cores.pin_main(self.p, Mock(side_effect=[identity, Mock()]))
        cmd = self.p.private.call_args.args[0]
        self.assertIn("456", cmd)
        self.assertIn('taskset -p c0 "$pid"', cmd)
        self.assertNotIn("taskset -a", cmd)

    def test_cleanup_scoped_to_guest(self):
        self.p.private.side_effect = None
        child = Mock()
        child.wait.return_value = 0
        cores.finish(self.p, (child, "abc123", False))
        cmd = self.p.private.call_args.args[0]
        self.assertIn("shutdown-complete=1", cmd)
        self.assertIn("STRATOS_ADB_RUN=abc123", cmd)
        self.assertIn("pidof winhandler.exe", cmd)

    def test_launcher_error_still_checks_for_orphans(self):
        self.p.private.side_effect = None
        child = Mock()
        child.wait.return_value = 1
        with self.assertRaises(SystemExit):
            cores.finish(self.p, (child, "abc123", False))
        self.p.private.assert_called_once()

    def test_verified_sample_reports_wrapper_exit(self):
        self.p.private.side_effect = None
        child = Mock()
        child.wait.return_value = 1
        with patch("builtins.print") as report:
            cores.finish(self.p, (child, "abc123", True))
        self.assertIn("returned 1", report.call_args.args[0])
        self.p.private.side_effect = RuntimeError("not idle")
        with self.assertRaises(RuntimeError):
            cores.finish(self.p, (child, "abc123", True))
