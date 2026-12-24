"""Check the synthetic instruction probe under emulation, never its speed."""
import csv
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "tools/android/oryon_loads.c"


@unittest.skipUnless(hasattr(os, "sched_getaffinity") and all(shutil.which(cmd) for cmd in
                     ("aarch64-linux-gnu-gcc", "qemu-aarch64", "taskset")), "needs Linux AArch64 cross tools")
class OryonLoadsTest(unittest.TestCase):
    def test_aligned_and_fault_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "check"
            subprocess.run(["aarch64-linux-gnu-gcc", "-static", "-std=c11", "-Wall", "-Wextra",
                            "-Werror", "-O2", SOURCE, "-o", binary], check=True, timeout=30)
            core = str(min(os.sched_getaffinity(0)))
            for model in ("max", "cortex-a53"):
                output = subprocess.check_output(
                    ["taskset", "-c", core, "qemu-aarch64", "-cpu", model, binary],
                    text=True, timeout=30)
                rows = list(csv.DictReader(io.StringIO(output)))
                self.assertEqual(len(rows), 16)
                self.assertEqual({(r["op"], int(r["offset"])) for r in rows},
                                 {(op, off) for op in ("ldr", "ldar", "ldapr", "ldapur")
                                  for off in (0, 1, 12, 60)})
                for row in rows:
                    status = row["status"]
                    self.assertIn(status, ("ok", "SIGBUS", "SIGILL"))
                    if row["op"] == "ldr" or (row["op"] == "ldar" and row["offset"] == "0"):
                        self.assertEqual(status, "ok")
                    if model == "cortex-a53" and row["op"] in ("ldapr", "ldapur"):
                        self.assertEqual(status, "SIGILL")
                    if status == "ok":
                        self.assertGreater(float(row["median_ns_per_load"]), 0)
                    else:
                        self.assertEqual(row["median_ns_per_load"], "")
