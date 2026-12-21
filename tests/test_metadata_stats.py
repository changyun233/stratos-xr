import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from metadata_stats import rows


class MetadataStatsTest(unittest.TestCase):
    def test_forwarding_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "directory").mkdir()
            lib = work / "host.so"
            probe = work / "open-x86_64.exe"
            subprocess.run(["cc", "-std=c11", "-O2", "-shared", "-fPIC", "-Wall", "-Werror",
                            ROOT / "tools/android/metadata-stats.c", "-ldl", "-o", lib], check=True)
            subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Werror", ROOT / "tests/metadata-stats.c",
                            "-o", probe], check=True)
            def run(mode):
                output = work / mode
                output.write_bytes(bytes(968))
                output.chmod(0o600)
                env = os.environ.copy()
                env["STRATOS_METADATA_PROBE"] = probe.name if mode != "wrong_name" else "another"
                if mode != "baseline":
                    env["LD_PRELOAD_FOR_TEST"] = str(lib)
                # Set the opt-in PID inside the last shell immediately before exec.
                script = 'exec 9<>"$1"; export STRATOS_METADATA_PID=$$; '
                if mode != "baseline":
                    script += 'export LD_PRELOAD="$LD_PRELOAD_FOR_TEST"; '
                if mode == "wrong_pid":
                    script += 'STRATOS_METADATA_PID=0; '
                result = subprocess.check_output(["sh", "-c", script + 'exec "$2"', "sh", output, probe],
                                                 env=env, cwd=work)
                return result, output.read_bytes()

            baseline, zero = run("baseline")
            self.assertEqual(zero, bytes(968))
            for mode in ("wrong_name", "wrong_pid"):
                self.assertEqual(run(mode), (baseline, zero))
            actual, counters = run("enabled")
            self.assertEqual(actual, baseline)
            expected = [(2,1), (1,0), (1,0), (2,1), (1,0), (129,1), (1,0), (1,0), (3,1), (2,0)]
            data = list(rows(counters))
            self.assertEqual([(r[2], r[3]) for r in data], expected * 3)
            self.assertTrue(all(r[4] == (r[2] + 63)//64 and r[5] >= 0 for r in data))

    def test_invalid_page(self):
        for raw in (b"", bytes(968)):
            with self.assertRaises(ValueError):
                list(rows(raw))
