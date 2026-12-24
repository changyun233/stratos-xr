import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/android/thermal-snapshot.sh"


class ThermalSnapshotTest(unittest.TestCase):
    def snapshot(self, model="B3110", thermal="Thermal Status: 2"):
        commands = {
            "getprop": f"printf '%s\\n' '{model}'",
            "dumpsys": (
                'case "$1" in\n'
                f"thermalservice) printf '%s\\n' '{thermal}' ;;\n"
                "power) printf '%s\\n' '  mWakefulness=Awake' '  mStayOn=true' "
                "'  mIsPowered=true' '  mPlugType=1' '  mIsPowered=false' ;;\n"
                "esac"
            ),
            "ps": (
                "printf '%s\\n' NAME com.winlator.cmod com.winlator.cmod:vr_process "
                "wine64-preloader FlightSimulator.exe personal.process com.winlator_other"
            ),
        }
        with tempfile.TemporaryDirectory() as directory:
            for name, content in commands.items():
                path = Path(directory) / name
                path.write_text("#!/bin/sh\n" + content + "\n")
                path.chmod(0o755)
            return subprocess.run(
                ["sh", str(SCRIPT)],
                env={**os.environ, "PATH": f"{directory}:{os.environ['PATH']}"},
                capture_output=True,
                text=True,
            )

    def test_filters_power_and_processes(self):
        result = self.snapshot()
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertIn("status 2", lines)
        self.assertIn("wakefulness Awake", lines)
        self.assertIn("stay_on true", lines)
        self.assertIn("powered true", lines)
        self.assertIn("plug_type 1", lines)
        self.assertIn("winlator_processes com.winlator.cmod,com.winlator.cmod:vr_process", lines)
        self.assertIn("workload_processes wine64-preloader,FlightSimulator.exe", lines)
        self.assertEqual(len(dict(line.split() for line in lines)), len(lines))
        self.assertNotIn("powered false", lines)
        self.assertNotIn("personal.process", result.stdout)
        self.assertNotIn("com.winlator_other", result.stdout)

    def test_unknown_status_and_model_mismatch(self):
        self.assertIn("status unknown", self.snapshot(thermal="Cached temperatures:").stdout)
        result = self.snapshot(model="other")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
