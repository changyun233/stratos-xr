"""Host tests of the guarded cache statistics file, counters and reader."""
import os
import json
from copy import deepcopy
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from scripts.window_cache_stats import (
    KEYS, HEADER, ROW, LINK_OFFSET, LINK_KEYS, LINK_VALUES, decode, decode_page, delta, capture, compare, timed_device, main,
)
from scripts.window_fex import CACHE_STATS_SHA256, LINK_STATS_SHA256


class WindowCacheStatsTest(unittest.TestCase):
    def link_page(self, **changes):
        data = bytearray(4096)
        HEADER.pack_into(data, 0, b"FXCACHE1", 1, len(KEYS))
        HEADER.pack_into(data, LINK_OFFSET, b"FXLINKS1", 1, len(LINK_KEYS))
        values = dict(Clears=3, EmptyClears=2, NodesAtClear=2, PeakNodesAtClear=2,
                      UsedAdded=448, UsedRemoved=0, PeakLiveUsed=448,
                      RetiredAdded=336, RetiredRemoved=0, PeakLiveRetired=336)
        LINK_VALUES.pack_into(data, LINK_OFFSET + HEADER.size, *(values | changes).values())
        return data

    def test_archive_formats_and_reserved_bytes(self):
        data = self.link_page()
        self.assertEqual(decode_page(data)["links"]["RetiredAdded"], 336)
        with self.assertRaises(ValueError):
            decode(data)
        base = data[:LINK_OFFSET] + bytes(4096 - LINK_OFFSET)
        self.assertEqual(decode_page(base), {"counters": decode(base), "links": None})
        for offset in (0, 8, 12, HEADER.size + ROW.size * len(KEYS), LINK_OFFSET - 1,
                       LINK_OFFSET, LINK_OFFSET + 8, LINK_OFFSET + 12, LINK_OFFSET + HEADER.size + LINK_VALUES.size, 4095):
            corrupt = data.copy()
            corrupt[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                decode_page(corrupt)
        for corrupt in (data[:-1], data + b"0"):
            with self.assertRaises(ValueError):
                decode_page(corrupt)
        header = (ROOT / "patches/fex/block-links-stats.patch").read_text()
        native = header.split("enum class Key : uint32_t {", 1)[1].split("+};", 1)[0]
        self.assertEqual([s.strip() for s in native.replace("+", "").split(",")], LINK_KEYS + ["Count"])

    def test_guarded_link_capture_and_live_accounting(self):
        data = self.link_page()
        def device(cmd):
            self.assertIn(LINK_STATS_SHA256, cmd)
            self.assertNotIn(CACHE_STATS_SHA256, cmd)
            for flag in ("CACHE_STATS", "LINK_STATS"):
                self.assertIn(f"grep -qx STRATOS_FEX_{flag}=1", cmd)
            return b"8 22.00\n" + data + b"22.01\n"

        snap = capture(4, 120, device, links=True)
        self.assertEqual(snap["live"], {"live_used_bytes": 448, "live_retired_payload_bytes_estimate": 336})
        with (patch.object(sys, "argv", ["reader", "--capture-links", "4", "120"]),
              patch("scripts.window_cache_stats.timed_device", side_effect=device),
              patch.object(sys, "stdout", new_callable=StringIO) as out):
            main()
            self.assertEqual(json.loads(out.getvalue()), snap)

        def baseline_device(cmd):
            self.assertIn(CACHE_STATS_SHA256, cmd)
            self.assertNotIn(LINK_STATS_SHA256, cmd)
            return b"8 22.00\n" + data + b"22.01\n"
        with self.assertRaises(ValueError):
            capture(4, 120, baseline_device)
        data[LINK_OFFSET:] = bytes(4096 - LINK_OFFSET)
        with self.assertRaises(ValueError):
            capture(4, 120, device, links=True)
        self.assertNotIn("links", capture(4, 120, baseline_device))
        for change in (dict(UsedRemoved=500), dict(PeakLiveRetired=600), dict(PeakLiveUsed=200),
                       dict(EmptyClears=4), dict(PeakNodesAtClear=1), dict(RetiredRemoved=1)):
            data[:] = self.link_page(**change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                capture(4, 120, device, links=True)

    def test_link_delta_and_invalid_snapshots(self):
        def get(data, clock):
            return capture(4, 120, lambda cmd: b"8 " + clock + b"\n" + data + clock + b"\n", links=True)
        a = get(self.link_page(), b"22.00")
        b = get(self.link_page(UsedRemoved=448, RetiredRemoved=336), b"23.00")
        diff = compare(a, b)
        self.assertEqual(set(diff), {"counters", "links"})
        self.assertEqual(diff["links"]["change_in_live"], {"live_used_bytes": -448, "live_retired_payload_bytes_estimate": -336})
        self.assertEqual(diff["links"]["lifetime_peaks_at_end"]["PeakLiveUsed"], 448)
        self.assertEqual(diff["links"]["increments"]["RetiredRemoved"], 336)
        with tempfile.TemporaryDirectory() as tmp:
            args = [str(ROOT / "scripts/window_cache_stats.py"), "--delta"]
            for name, snap in (("a", a), ("b", b)):
                path = Path(tmp) / name
                path.write_text(json.dumps(snap))
                args.append(str(path))
            output = subprocess.check_output([sys.executable, "-B", *args])
            self.assertEqual(json.loads(output), diff)

        old = {k: v for k, v in b.items() if k not in ("live", "links")}
        for first, last in ((a, old), (old, a), (a, b | {"live": {}}), (a, b | {"links": None}),
                            (a, b | {"inode": 9}), (a, b | {"uptime_cs": a["uptime_cs"]})):
            with self.assertRaises(ValueError):
                compare(first, last)
        for field, key, bad in (("links", "PeakLiveRetired", 300), ("links", "UsedAdded", 2**64),
                                ("links", "NodesAtClear", True), ("live", "live_used_bytes", 2),
                                ("live", "live_used_bytes", False), ("links", "extra", 5)):
            snap = deepcopy(b)
            snap[field][key] = bad
            with self.subTest(field=field, key=key, bad=bad), self.assertRaises(ValueError):
                compare(a, snap)
        regressed = get(self.link_page(EmptyClears=1, NodesAtClear=3), b"23.00")
        with self.assertRaises(ValueError):
            compare(a, regressed)
        # Both endpoints are possible, but additional retired payload requires a clear.
        inconsistent = get(self.link_page(RetiredAdded=340, PeakLiveRetired=340), b"23.00")
        with self.assertRaises(ValueError):
            compare(a, inconsistent)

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
