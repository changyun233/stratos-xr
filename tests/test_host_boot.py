from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import boot_compare, host_boot


class HostBootTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.proc = self.root / "proc"
        self.proc.mkdir()

    def process(self, pid, comm, argv0, *, ticks=120, state=b"S", extra=b""):
        directory = self.proc / str(pid)
        directory.mkdir()
        fields = [state] + [b"0"] * 18 + [str(ticks).encode("ascii"), b"0"]
        (directory / "comm").write_bytes(comm + b"\n")
        (directory / "stat").write_bytes(str(pid).encode("ascii") + b" (" + comm + b") " + b" ".join(fields))
        (directory / "cmdline").write_bytes(argv0 + b"\0" + extra)
        return directory

    def test_matches_full_game_only_after_comm_filter(self):
        self.process(21, b"FlightSimulator", b"Z:\\games\\FlightSimulator2024.exe", ticks=234)
        self.process(22, b"proton", b"/usr/bin/proton", extra=b"FlightSimulator2024.exe\0")
        self.process(23, b"wineserver", b"/usr/bin/wineserver")
        self.process(24, b"FlightSimulator", b"/tmp/FlightSimulatorOther.exe")
        self.process(25, b"FlightSimulator", b"FlightSimulator2024.exe", state=b"Z")
        with patch.object(host_boot, "has_game_argv0", wraps=host_boot.has_game_argv0) as check, \
                patch.object(host_boot, "read_stat", wraps=host_boot.read_stat) as stat:
            self.assertEqual(host_boot.find_game(proc=self.proc), host_boot.Process(21, 234))
        self.assertEqual(check.call_count, 2)
        self.assertEqual(stat.call_count, 4)
        self.assertIsNone(host_boot.find_game(22, proc=self.proc))

    def test_explicit_game_pid_handles_renamed_main_thread(self):
        self.process(21, b"Main (Thread)", b"/games/FLIGHTSIMULATOR2024.EXE")
        self.assertIsNone(host_boot.find_game(proc=self.proc))
        self.assertEqual(host_boot.find_game(21, proc=self.proc), host_boot.Process(21, 120))

    def test_known_ace_main_thread_name_is_an_automatic_candidate(self):
        self.process(21, b"ACE: WinMain_Z ", b"Z:\\games\\FlightSimulator2024.exe")
        self.process(22, b"ACE: WinMain_Z ", b"/usr/bin/other.exe")
        self.assertEqual(host_boot.find_game(proc=self.proc), host_boot.Process(21, 120))

    def test_multiple_game_instances_require_selecting_a_pid(self):
        for pid in (21, 22):
            self.process(pid, b"FlightSimulator", b"FlightSimulator2024.exe")
        with self.assertRaisesRegex(ValueError, "Multiple MSFS processes"):
            host_boot.find_game(proc=self.proc)
        self.assertEqual(host_boot.find_game(22, proc=self.proc).pid, 22)

    def test_process_replacement_or_exit_during_inspection(self):
        proc = self.process(21, b"FlightSimulator", b"FlightSimulator2024.exe")
        before = (host_boot.GAME_COMM, b"S", 120)
        for after in ((host_boot.GAME_COMM, b"S", 121), (host_boot.GAME_COMM, b"Z", 120), None):
            with self.subTest(after=after), patch.object(host_boot, "read_stat", side_effect=[before, after]):
                self.assertIsNone(host_boot.inspect_process(proc))

    def test_argument_read_stops_at_first_nul(self):
        argv0 = b"/games/FlightSimulator2024.exe\0"
        raw = BytesIO(argv0 + b"ignored-following-argument\0")
        with patch.object(host_boot.os, "open", return_value=10), \
                patch.object(host_boot.os, "fdopen", return_value=nullcontext(raw)):
            self.assertTrue(host_boot.has_game_argv0(1))
        self.assertEqual(raw.tell(), len(argv0))

    def test_ticks_produce_inclusive_bounds_and_clip_to_observation(self):
        process = host_boot.Process(21, 123)
        status = host_boot.observe(process, 100, 2_000_000_000)
        self.assertEqual(status["process_created"], {"earliest_ns": 1_230_000_000, "latest_ns": 1_239_999_999})
        self.assertEqual(status["elapsed_since_creation"], {"min_ns": 760_000_001, "max_ns": 770_000_000})
        just_started = host_boot.observe(process, 100, 1_233_000_000)
        self.assertEqual(just_started["elapsed_since_creation"], {"min_ns": 0, "max_ns": 3_000_000})
        with self.assertRaisesRegex(ValueError, "ahead of CLOCK_BOOTTIME"):
            host_boot.observe(process, 100, 1_229_000_000)

    def test_cli_creates_comparator_record_and_preserves_existing_records(self):
        manifest = self.root / host_boot.MANIFEST
        manifest.write_bytes(b'"AppState"\n{\n\t"buildid"\t"27379955"\n\t"Other"\t"ignored"\n}\n')
        record = self.root / "linux-boot.json"
        arguments = ["--pid", "21", "--steamapps", str(self.root), "--cache-state", "warm", "--record", str(record)]
        output, errors = StringIO(), StringIO()
        with patch.object(host_boot, "find_game", return_value=host_boot.Process(21, 123)) as find, \
                patch.object(host_boot.os, "sysconf", return_value=100), \
                patch.object(host_boot.time, "clock_gettime_ns", return_value=2_000_000_000) as clock, \
                redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(host_boot.main(arguments), 0)
            clock.assert_called_once_with(host_boot.time.CLOCK_BOOTTIME)
            find.assert_called_once_with(21)
            before = record.read_bytes()
            self.assertEqual(host_boot.main(arguments), 2)
        self.assertEqual(record.read_bytes(), before)
        result = json.loads(output.getvalue())
        self.assertEqual(result["build_id"], "27379955")
        self.assertEqual(result["observed_ns"], 2_000_000_000)
        self.assertNotIn("ignored", output.getvalue())
        comparison_record = json.loads(before)
        run = boot_compare.read_run(comparison_record, boot_compare.HOST)
        self.assertIsNone(run.menu_ready)
        self.assertEqual(run.cache_state, "warm")
        self.assertEqual(comparison_record["process_created"], result["process_created"])

    def test_cli_reports_absent_game_without_creating_record(self):
        output = StringIO()
        record = self.root / "linux-boot.json"
        with patch.object(host_boot, "find_game", return_value=None), \
                patch.object(host_boot, "installed_build") as manifest, redirect_stdout(output):
            self.assertEqual(host_boot.main(["--no-build", "--record", str(record)]), 1)
        self.assertEqual(json.loads(output.getvalue())["state"], "not-running")
        self.assertFalse(record.exists())
        manifest.assert_not_called()


if __name__ == "__main__":
    unittest.main()
