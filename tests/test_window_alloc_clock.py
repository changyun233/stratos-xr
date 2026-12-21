from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from scripts import window_alloc_clock as clock


BOOT = {"platform": "pico", "schema_version": 1, "clock": "CLOCK_BOOTTIME",
        "pid": 105, "start_ticks": 556,
        "process_created": {"earliest_ns": 5560000000, "latest_ns": 5569999999}}
FILE = "window-alloc-12-1-230.csv"
TOKEN = "clock-00001001ffff0000:65082:44444"
FIRST = f"105 556 {FILE} {TOKEN}:0 6.10 5850120000 6.22"
NEXT = f"105 556 {FILE} {TOKEN}:1 9.05 8950120000 9.52"


class ClockTest(unittest.TestCase):
    def test_quantized_shell_times(self):
        key, values = clock.parse([FIRST, NEXT], BOOT)
        self.assertEqual(key, (FILE, TOKEN))
        self.assertEqual(values[0], {"qpc_ns": 5850120000,
                                     "boottime": {"earliest_ns": 6100000000, "latest_ns": 6229999999}})

    def test_untrusted_streams(self):
        for old, new in (("105", "106"), ("556", "655"), ("65082", "65081"), ("44444", "44445"),
                         ("ffff", "fffe"), (FILE, "../" + FILE), ("-12-", "-11-"), (":1 ", ":0 "),
                         ("9.05", "6.22"), ("9.52", "8.50"), ("8950120000", "5000000000"),
                         ("9.52", "NaN")):
            with self.subTest(change=(old, new)), self.assertRaises(ValueError):
                clock.parse([FIRST, NEXT.replace(old, new)], BOOT)
        for lines in ([], [FIRST.replace("6.10", "5.55")], [NEXT, FIRST]):
            with self.assertRaises(ValueError):
                clock.parse(lines, BOOT)

    def test_capture_sends_validated_names_and_does_not_replace_log(self):
        with TemporaryDirectory() as directory, patch.object(clock.subprocess, "check_output") as adb:
            args = SimpleNamespace(log=Path(directory) / "clock", samples=1, interval=15, filename="../bad")
            with self.assertRaises(ValueError):
                clock.capture(args, BOOT)
            adb.assert_not_called()
            args.filename = FILE
            adb.return_value = FIRST.encode("ascii")
            with redirect_stdout(StringIO()):
                clock.capture(args, BOOT)
            self.assertEqual(args.log.read_text().splitlines(), [FIRST])
            self.assertEqual(adb.call_args.args[0][-3:], ["105", "556", FILE])
            with self.assertRaises(FileExistsError):
                clock.capture(args, BOOT)
            adb.assert_called_once()
