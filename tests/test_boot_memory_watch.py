import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import boot_memory_watch as watch


class MemoryWatchTest(unittest.TestCase):
    def test_one_stream_checks_process_identity_and_avoids_private_fields(self):
        command = watch.stream_command(10,9,"27379955",5,30)
        self.assertEqual(subprocess.run(["sh","-n"],input=command,text=True,check=False).returncode,0)
        self.assertIn('"/proc/$1/stat"',command)
        self.assertIn("27379955",command)
        self.assertNotIn("/environ",command)
        self.assertNotIn("/cmdline",command)
        self.assertNotIn("/task/",command)

    def test_sparse_rollup_guard_and_validation(self):
        with self.assertRaises(ValueError):
            watch.stream_command(10,9,"27379955",5,29)
        with self.assertRaises(ValueError):
            watch.stream_command(10,9,"27379955",2,30)
        with self.assertRaises(ValueError):
            watch.stream_command(10,9,"bad",5,30)
        command = watch.stream_command(10,9,"27379955",7,30)
        self.assertIn("if test 5 -gt 0",command)

    def test_parse_missing_values_and_separate_rollup_interval(self):
        sample = watch.parse_sample("sample 10.01 10.02 10 4 3 4 - 6 7 8 9 10")
        self.assertEqual(sample["major_faults"],4)
        self.assertIsNone(sample["vm_swap_kib"])
        self.assertEqual(sample["first_ns"],10010000000)
        self.assertEqual(sample["last_ns"],10029999999)
        rollup = watch.parse_sample("rollup 1.00 1.01 64 -")
        self.assertEqual(rollup["pss_kib"],64)
        self.assertIsNone(rollup["swap_pss_kib"])
        with self.assertRaises(ValueError):
            watch.parse_sample("rollup 1.02 1.01 64 4")

    def test_stream_requires_verified_rows_and_a_normal_exit_marker(self):
        sample = "sample 10.01 10.02 10 4 3 4 - 6 7 8 9 10\n"
        normal = "end game-exited\n"
        for lines, returncode, expected in (([sample, normal], 0, 0), ([normal], 0, 1),
                                             ([sample], 0, 1), ([sample], 255, 1)):
            with self.subTest(lines=lines, returncode=returncode):
                process = Mock(stdout=lines)
                process.wait.return_value = returncode
                out = io.StringIO()
                with patch.object(watch.sys, "stderr", io.StringIO()) as err:
                    self.assertEqual(watch.collect(process, out, 0), expected)
                self.assertEqual(bool(out.getvalue()), sample in lines)
                self.assertEqual(bool(err.getvalue()), expected != 0)

    def test_stream_reports_runtime_page_size_or_null(self):
        sample = "sample 10.01 10.02 10 4 3 4 - 6 7 8 9 10\n"
        for header, expected in (("page-size 4096\n", 4096), ("page-size -\n", None)):
            process = Mock(stdout=[header, sample, "end game-exited\n"])
            process.wait.return_value = 0
            out = io.StringIO()
            self.assertEqual(watch.collect(process, out, 0), 0)
            self.assertIn(f'"page_size_bytes": {expected if expected is not None else "null"}',out.getvalue())

    def test_shell_reads_process_fault_fields_and_treats_bad_rollup_as_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proc = root / "10"
            proc.mkdir()
            marker = root / "marker"
            marker.write_text("2537590 27379955 1 1\n")
            fields = ["S", *(["0"] * 19)]
            fields[7], fields[9], fields[19] = "123", "4", "987"
            (proc / "stat").write_text("10 (test name) extra) " + " ".join(fields) + "\n")
            (proc / "schedstat").write_text("704 211 6\n")
            (proc / "status").write_text("VmSwap: 231 kB\n")
            (proc / "smaps_rollup").write_text("Pss: unreliable kB\nSwapPss: 26 kB\n")
            env = os.environ | {"MEMORY_WATCH_TEST_PROC": directory}

            def invoke(script, ticks):
                mock_proc = script.replace("/proc/$1", "$MEMORY_WATCH_TEST_PROC/$1")
                return subprocess.run(["sh", "-c", mock_proc, "test", "10", ticks, str(marker), "27379955"],
                                      capture_output=True, text=True, env=env)

            game = invoke(watch.GAME_READ, "987")
            self.assertEqual((game.returncode, game.stdout), (0, "123 4 704 211 231\n"))
            self.assertEqual(invoke(watch.GAME_READ, "999").returncode, 3)
            self.assertEqual(invoke(watch.ROLLUP_READ, "987").stdout, "- 26\n")
