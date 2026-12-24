import hashlib
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest

from scripts import run_aot_device as aot


class FakePico:
    def __init__(self, failure=None, final_adb_status=0):
        self.calls = []
        self.snapshots = 0
        self.failure = failure
        self.final_adb_status = final_adb_status

    def thermal(self):
        return {"status": "0", "cpu5_cap_kHz": "1900800", "cpu6_cap_kHz": "1497600"}

    def verify(self):
        pass

    def ready(self):
        return True

    def digests(self):
        self.snapshots += 1
        return {name: str(self.snapshots if name == "user.reg" else 0) * 64
                for name in aot.REGISTRIES}

    def private(self, command, *, data=None, check=True, timeout=45):
        self.calls.append(command)
        if "mktemp" in command:
            return CompletedProcess([], 0, b"aot-mixed.1A2B3C4D\n")
        if data is not None:
            checksum = hashlib.sha256(data).hexdigest().encode()
            return CompletedProcess([], 0, checksum + b"  file\n")
        if timeout == 130:
            code = self.failure or 0
            adb_code = self.final_adb_status if "ec.dll' 3\n" in command else code
            return CompletedProcess([], adb_code, b"program output\r\n",
                                    f"program stderr\nAOT_PROGRAM_EXIT={code}\n".encode())
        return CompletedProcess([], 0, b"")


class DeviceSweepTest(unittest.TestCase):
    def run_fixture(self, pico):
        with TemporaryDirectory() as tmp:
            fixture = Path(tmp)
            names = ("check.exe", "bench.exe", "x64.dll", "ec.dll")
            for name in names:
                (fixture / name).write_bytes(b"MZ small fake fixture")
            out = fixture / "out"
            ok = aot.run(pico, fixture, out, check_pe=names[0], bench_pe=names[1],
                         x64_dll=names[2], ec_dll=names[3], trials=3)
            return ok, json.loads((out / "status.json").read_text()), {
                path.name: path.read_bytes() for path in out.iterdir()
            }

    def test_runs_all_trials_and_records_cleanup_and_hash_change_separately(self):
        pico = FakePico()
        ok, status, files = self.run_fixture(pico)
        self.assertTrue(ok)
        self.assertEqual([p["name"] for p in status["programs"]],
                         ["check", "bench-1", "bench-2", "bench-3"])
        self.assertTrue(all(p["exit_code"] == 0 for p in status["programs"]))
        self.assertEqual(status["registry_changed"], ["user.reg"])
        self.assertTrue(status["wine_idle"] and status["cleanup"])
        self.assertEqual(files["bench-1.stderr"], b"program stderr")
        for n in range(1, 4):
            self.assertTrue(any(f"ec.dll' {n}\n" in call for call in pico.calls))

    def test_hot_preflight_stops_before_staging(self):
        pico = FakePico()
        for value in ("2", "unknown"):
            pico.thermal = lambda: {"status": value}
            self.assertFalse(aot.thermal_check(pico, {"thermal": []}, "preflight"))
        self.assertFalse(pico.calls)

    def test_last_sample_invalidates_complete_run(self):
        for override in ({"status": "1"}, {"cpu6_cap_kHz": "1000000"}, {"cpu5_cap_kHz": ""}):
            pico = FakePico()
            normal = pico.thermal()
            samples = iter([normal] * 8 + [dict(normal, **override)])
            pico.thermal = lambda: next(samples)
            ok, status, _ = self.run_fixture(pico)
            self.assertFalse(ok)
            self.assertFalse(status["thermal_ok"])
            self.assertEqual(len(status["programs"]), 4)
            self.assertTrue(status["cleanup"])
            with TemporaryDirectory() as tmp:
                from scripts import aot_sweep
                (Path(tmp) / "status.json").write_text(json.dumps(status))
                with self.assertRaisesRegex(ValueError, "Thermal"):
                    aot_sweep.verified_outputs(Path(tmp))

    def test_program_failure_keeps_exit_code_and_cleanup(self):
        ok, status, files = self.run_fixture(FakePico(failure=7))
        self.assertFalse(ok)
        self.assertEqual(status["programs"], [{"name": "check", "exit_code": 7, "adb_exit_code": 7}])
        self.assertNotIn("bench-1.stdout", files)
        self.assertTrue(status["cleanup"])

    def test_last_adb_failure_is_not_reported_as_success(self):
        ok, status, _ = self.run_fixture(FakePico(final_adb_status=9))
        self.assertFalse(ok)
        self.assertEqual(status["programs"][-1],
                         {"name": "bench-3", "exit_code": 0, "adb_exit_code": 9})
        self.assertTrue(status["cleanup"])

    def test_missing_program_marker_remains_unverified(self):
        self.assertEqual(aot.program_status(b"preflight failed\n"), (None, b"preflight failed\n"))


if __name__ == "__main__":
    unittest.main()
