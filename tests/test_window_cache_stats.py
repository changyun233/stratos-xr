"""Host tests of the guarded cache statistics file, counters and reader."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from scripts.window_cache_stats import KEYS, HEADER, ROW, decode, delta, capture, compare, timed_device


class WindowCacheStatsTest(unittest.TestCase):
    def test_clock_brackets_the_app_reader(self):
        data = (HEADER.pack(b"FXCACHE1", 1, len(KEYS)) + b"\n\n").ljust(4096, b"\0")
        with patch("subprocess.check_output", return_value=b"20.12\n301\n" + data + b"20.22\n") as read:
            snap = capture(12, 34, timed_device)
        command = read.call_args.args[0][-1]
        self.assertEqual(command.count("/proc/uptime"), 2)
        self.assertLess(command.index("/proc/uptime"), command.index("run-as"))
        self.assertLess(command.index("cat <&3"), command.rindex("/proc/uptime"))
        self.assertEqual(snap["uptime_cs"], [2012, 2022])
        self.assertEqual(snap["inode"], 301)
        self.assertEqual(snap["counters"]["CompileRequest"]["unclassified"], 2570)

    def test_process_bound_snapshots(self):
        data = bytearray(4096)
        HEADER.pack_into(data, 0, b"FXCACHE1", 1, len(KEYS))
        first = capture(4, 120, lambda cmd: b"8 22.00\n" + data + b"22.01\n")
        ROW.pack_into(data, HEADER.size, 3, 0, 0)
        second = capture(4, 120, lambda cmd: b"8 22.05\n" + data + b"22.06\n")
        self.assertEqual(compare(first, second)["CompileRequest"]["unclassified"], 3)
        for edit in (dict(pid=5), dict(start_ticks=13), dict(inode=7),
                     dict(uptime_cs=[2201, 2205]), dict(uptime_cs=[2210, 2207])):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                compare(first, second | edit)
        for invalid in (b"8 22.10\n" + data + b"22.09\n", b"8 22.08\n" + data[:-1],
                        b"8 22.09\n" + data + b"@\n", b"0 22.08\n" + data + b"22.09\n"):
            with self.assertRaises(ValueError):
                capture(4, 120, lambda cmd: invalid)

    def test_schema_and_native_aggregate(self):
        # Read only the new-file hunk, so this test also runs before a full PE build.
        patch = (ROOT / "patches/fex/window-cache-stats.patch").read_text()
        header = patch.split("+++ b/FEXCore/include/FEXCore/Core/WindowCacheStats.h\n")[1]
        source = "\n".join(line[1:] for line in header.splitlines() if line.startswith("+"))
        enum = source.split("enum class Key : uint32_t {", 1)[1].split("};", 1)[0]
        self.assertEqual([name.strip() for name in enum.split(",")], KEYS + ["Count"])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            include = root / "FEXCore/Core/WindowCacheStats.h"
            include.parent.mkdir(parents=True)
            include.write_text(source)
            start = patch.index("+static void OpenWindowCacheStats")
            end = patch.index("\n+}\n", start) + 3
            helper = "\n".join(line[1:] for line in patch[start:end].splitlines())
            (root / "window-open.inc").write_text(helper)
            exe = root / "test"
            subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-O2", "-Wall", "-Wextra",
                            "-Werror", "-pthread", "-I", str(root),
                            str(ROOT / "tests/test-window-cache-stats.cpp"), "-o", str(exe)], check=True)
            page = root / "counts.bin"
            subprocess.run([str(exe), str(page)], check=True)
            counts = decode(page.read_bytes())
        self.assertEqual(counts["Lookup"], dict(unclassified=0, file=15000, other=15000))
        self.assertEqual(counts["HitInstalled"], counts["Lookup"])
        self.assertEqual(counts["PostIRRace"]["file"], 1)
        self.assertEqual(counts["WriterFailed"]["unclassified"], 1)
        self.assertEqual(sum(sum(row.values()) for row in counts.values()), 60002)

    def test_reader(self):
        data = bytearray(4096)
        HEADER.pack_into(data, 0, b"FXCACHE1", 1, len(KEYS))
        before = decode(data)
        ROW.pack_into(data, HEADER.size, 4, 0, 0)
        after = decode(data)
        self.assertEqual(delta(before, after)["CompileRequest"]["unclassified"], 4)
        with self.assertRaises(ValueError):
            delta(after, before)
        with self.assertRaises(ValueError):
            decode(data[:1000])
        data[-1] = 9
        with self.assertRaises(ValueError):
            decode(data)
        with self.assertRaises(ValueError):
            decode(bytes(4096))


if __name__ == "__main__":
    unittest.main()
