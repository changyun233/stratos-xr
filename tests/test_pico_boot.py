from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import boot_compare, pico_boot


class PicoBootTest(unittest.TestCase):
    identity = pico_boot.Identity(1234, 123, 100, "27379955")

    def test_uptime_and_process_tick_truncation_are_both_included(self):
        observed = pico_boot.parse_uptime(b"2.00 3.19\n")
        self.assertEqual(observed, boot_compare.Bounds(2_000_000_000, 2_009_999_999))
        status = pico_boot.observe(self.identity, observed)
        self.assertEqual(status["process_created"], {"earliest_ns": 1_230_000_000, "latest_ns": 1_239_999_999})
        self.assertEqual(status["elapsed_since_creation"], {"min_ns": 760_000_001, "max_ns": 779_999_999})
        with self.assertRaisesRegex(ValueError, "ahead of Android uptime"):
            pico_boot.observe(self.identity, pico_boot.parse_uptime(b"1.22 2.34\n"))

    def test_uptime_rejects_missing_inexact_and_out_of_range_values(self):
        for raw in (b"Permission denied", b"1.2 3.45", b"-1.21 3.45", b"1.21", b"18446744074.00 3.45"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                pico_boot.parse_uptime(raw)

    def test_sample_rechecks_pid_ticks_build_and_hz_after_uptime(self):
        for replacement in (pico_boot.Identity(4321, 123, 100, "27379955"),
                            pico_boot.Identity(1234, 124, 100, "27379955"),
                            pico_boot.Identity(1234, 123, 100, "27379956"),
                            pico_boot.Identity(1234, 123, 250, "27379955")):
            with self.subTest(replacement=replacement), \
                    patch.object(pico_boot, "read_identity", side_effect=[self.identity, replacement]), \
                    patch.object(pico_boot, "read_clock", return_value=boot_compare.Bounds(2_000_000_000, 2_009_999_999)):
                with self.assertRaisesRegex(ValueError, "changed during clock sampling"):
                    pico_boot.sample(["adb"], 1234)

    def test_sample_rejects_wrong_expected_tick_or_build_before_observation(self):
        with patch.object(pico_boot, "read_identity", return_value=self.identity), \
                patch.object(pico_boot, "read_clock") as clock:
            with self.assertRaisesRegex(ValueError, "launch changed"):
                pico_boot.sample(["adb"], 1234, expected_ticks=124)
            with self.assertRaisesRegex(ValueError, "build does not match"):
                pico_boot.sample(["adb"], 1234, expected_build="27142086")
        clock.assert_not_called()

    def test_clock_cli_only_reads_shell_uptime_and_honors_ambient_serial(self):
        output = StringIO()
        with patch.dict(pico_boot.os.environ, {"ANDROID_SERIAL": "mock-pico"}), \
                patch.object(pico_boot.subprocess, "check_output", return_value=b"30.50 50.20\n") as adb, \
                redirect_stdout(output):
            self.assertEqual(pico_boot.main(["--clock"]), 0)
        self.assertEqual(adb.call_args.args[0], ["adb", "-s", "mock-pico", "shell", "-T", "cat /proc/uptime"])
        self.assertEqual(adb.call_count, 1)
        self.assertEqual(json.loads(output.getvalue())["observed"],
                         {"earliest_ns": 30_500_000_000, "latest_ns": 30_509_999_999})

    def test_cli_creates_compatible_evidence_and_preserves_existing_evidence(self):
        status = pico_boot.observe(self.identity, boot_compare.Bounds(2_000_000_000, 2_009_999_999))
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            output = Path(temporary) / "pico-boot.json"
            args = ["--serial", "mock-pico", "--pid", "1234", "--expect-start-ticks", "123",
                    "--expect-build", "27379955", "--record", str(output), "--cache-state", "warm"]
            with patch.object(pico_boot, "sample", return_value=status) as sample:
                self.assertEqual(pico_boot.main(args), 0)
                sample.assert_called_once_with(["adb", "-s", "mock-pico"], 1234, 123, "27379955")
                data = output.read_bytes()
                self.assertEqual(pico_boot.main(args), 2)
                self.assertEqual(output.read_bytes(), data)
            record = json.loads(data)
            run = boot_compare.read_run(record, boot_compare.PICO)
            self.assertIsNone(run.menu_ready)
            self.assertEqual(run.cache_state, "warm")
            self.assertEqual(record["process_created"], status["process_created"])

    def test_cli_refuses_record_when_clock_or_process_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as temporary, redirect_stderr(StringIO()):
            output = Path(temporary) / "pico-boot.json"
            error = subprocess.CalledProcessError(1, "mock adb")
            with patch.object(pico_boot, "sample", side_effect=error):
                self.assertEqual(pico_boot.main(["--serial", "mock-pico", "--record", str(output)]), 2)
            self.assertFalse(output.exists())

    def test_full_sampling_pins_implicit_adb_device_to_one_serial(self):
        status = pico_boot.observe(self.identity, boot_compare.Bounds(2_000_000_000, 2_009_999_999))
        with patch.dict(pico_boot.os.environ), \
                patch.object(pico_boot.subprocess, "check_output", return_value=b"mock-pico\n") as command, \
                patch.object(pico_boot, "sample", return_value=status) as sample, redirect_stdout(StringIO()):
            pico_boot.os.environ.pop("ANDROID_SERIAL", None)
            self.assertEqual(pico_boot.main([]), 0)
        self.assertEqual(command.call_args.args[0], ["adb", "get-serialno"])
        sample.assert_called_once_with(["adb", "-s", "mock-pico"], None, None, None)


class PicoBootProcessGuardTest(unittest.TestCase):
    response = b"1234 123 100\n2537590 27379955 10668526350 28746"

    def test_run_as_reads_process_start_clock_and_expected_build_marker(self):
        with patch.object(pico_boot, "shell", return_value=self.response) as adb:
            self.assertEqual(pico_boot.read_identity(["adb"], 1234), PicoBootTest.identity)
        command = shlex.split(adb.call_args.args[1])
        self.assertEqual(command[:4], ["run-as", "com.winlator.cmod", "sh", "-ec"])
        script = command[4]
        for fragment in ('readlink files/imagefs/home/xuser', './xuser-4', '.stratos-ui-test',
                         '"/proc/$pid/stat"', 'print $20', 'getconf CLK_TCK', pico_boot.MARKER):
            self.assertIn(fragment, script)

    def test_marker_and_process_fields_must_be_valid(self):
        for response in (self.response.replace(b"2537590", b"1234567"), self.response.replace(b"28746", b"zero"),
                         self.response.replace(b"1234", b"1235"), self.response.replace(b"123 100", b"oops 100")):
            with self.subTest(response=response), patch.object(pico_boot, "shell", return_value=response):
                with self.assertRaises(ValueError):
                    pico_boot.read_identity(["adb"], 1234)

    def test_shell_guard_rejects_wrong_container_or_msfs_directory(self):
        with patch.object(pico_boot, "shell", return_value=self.response) as adb:
            pico_boot.read_identity(["adb"])
        script = shlex.split(adb.call_args.args[1])[-1]
        script = script.replace("ps -A -o PID,NAME", "cat fake-ps").replace("getconf CLK_TCK", "printf %s 100")
        script = script.replace('"/proc/$pid', '"fake-proc/$pid')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / pico_boot.HOME
            marker = root / pico_boot.MARKER
            marker.parent.mkdir(parents=True)
            marker.write_bytes(self.response.splitlines()[1])
            (home / ".stratos-ui-test").touch()
            link = home.parent / "xuser"
            link.symlink_to("./xuser-4")
            proc = root / "fake-proc/1234"
            proc.mkdir(parents=True)
            fields = [b"S"] + [b"0"] * 18 + [b"123"]
            (proc / "stat").write_bytes(b"1234 (ACE: Main) Win) " + b" ".join(fields))
            uid = pico_boot.os.getuid()
            (proc / "status").write_text(f"Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n", encoding="ascii")
            process_list = root / "fake-ps"
            process_list.write_bytes(b"PID NAME\n1234 C:\\stratos-xr\\MSFS2024\\FlightSimulator2024.exe\n"
                                     b"1235 /another/MSFS2024-bad/FlightSimulator2024.exe\n")
            result = subprocess.run(["sh", "-ec", script], cwd=root, check=True, capture_output=True)
            self.assertEqual(result.stdout, self.response)
            process_list.write_bytes(b"PID NAME\n1234 C:\\stratos-xr\\MSFS2024-bad\\FlightSimulator2024.exe\n")
            result = subprocess.run(["sh", "-ec", script], cwd=root, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            process_list.write_bytes(b"PID NAME\n1234 C:\\stratos-xr\\MSFS2024\\FlightSimulator2024.exe\n")
            (home / ".stratos-ui-test").unlink()
            result = subprocess.run(["sh", "-ec", script], cwd=root, capture_output=True)
            self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
