import hashlib
import json
from pathlib import Path
from subprocess import CalledProcessError, CompletedProcess, run as subprocess_run
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch

from scripts import run_foc_device as device


class FakePico:
    def __init__(self):
        self.calls = []
        self.verified = False
        self.samples = 0
        self.digests = 0
        self.awake = True
        self.bad_exit = False
        self.cleanup_status = 0
        self.shutdown_status = 0
        self.changed_registry = False
        self.clock_marker = b"FOC_NATIVE_TIME=0,70000000,20000000,10000000,123456,234,1"
        self.missing_pe = b""
        self.codemap = b""

    def verify(self):
        self.verified = True

    def thermal(self):
        self.samples += 1
        return {"status": "0", "cpu5_cap_kHz": "1950000", "cpu6_cap_kHz": "1500000",
                "wakefulness": "Awake" if self.awake else "Asleep"}

    def private(self, command, *, data=None, check=True, timeout=45):
        self.calls.append(command)
        stdout, stderr, status = b"", b"", 0
        if "sha256sum .wine/" in command:
            self.digests += 1
            digest = b"1" if self.changed_registry and self.digests > 1 else b"0"
            stdout = b"".join(digest * 64 + b"  .wine/" + key.encode() + b"\n" for key in device.aot.REGISTRIES)
        elif '! test -r "$wine_pe/$name"' in command:
            stdout = self.missing_pe
        elif "mktemp -d foc-probe" in command:
            stdout = b"foc-probe.aB12CD34\n"
        elif data is not None:
            stdout = hashlib.sha256(data).hexdigest().encode() + b"\n"
        elif "FOC_PROGRAM_EXIT" in command:
            stdout = b"guest stdout\n"
            stderr = b"guest stderr\n\nFOC_PROGRAM_EXIT=0\n"
            if "wine_timed_env FEX_" in command:
                stderr = b"guest stderr\n\n" + self.clock_marker + b"\n\nFOC_PROGRAM_EXIT=0\n"
            if self.bad_exit and "focprobe.exe" in command:
                status = 9
        elif "find . -name '*.bin'" in command:
            stdout = self.codemap
        elif 'cat "$cache"' in command:
            stdout = b"FXCC fixture"
        elif '"$proton/bin/wineserver" -k' in command:
            status = self.shutdown_status
        elif 'rm -rf "$trial"' in command:
            status = self.cleanup_status
        return CompletedProcess([], status, stdout, stderr)


class FocDeviceTest(unittest.TestCase):
    def exercise(self, pico, *, wide=False, large=False, partial=False, measure=False):
        fake_probe = ModuleType("scripts.foc_probe")
        fake_timing = ModuleType("scripts.foc_timing")
        fake_partial = ModuleType("scripts.foc_partial")
        payloads = {
            "libarm64ecfex.dll": b"MZ emulator STRATOS_FEX_REPLAY_MAIN",
            "FEXOfflineCompiler64.exe": b"MZ FOC",
            "original": b"MZ original",
            "changed": b"MZ changed",
        }
        def read_inputs(pair_dir, **options):
            self.assertEqual(options, {"partial": True} if partial else
                             {"large": True} if large else {"wide": True} if wide else {})
            return payloads, "ab" * 20

        fake_probe.read_inputs = read_inputs

        def series(transport, inputs, version, out):
            self.assertEqual(inputs, payloads)
            self.assertEqual(version, "ab" * 20)
            self.assertEqual(list(out.iterdir()), [])
            transport.put_probe(inputs["original"])
            status, output = transport.run([device._PROBE], {
                "FEX_ENABLECODECACHINGWIP": "1",
                "FEX_APP_CACHE_LOCATION": "C:\\foc\\data\\",
                "STRATOS_FEX_AOT_PROBE": "1",
            })
            self.assertEqual(status, 0)
            self.assertEqual(output, b"guest stdout\nguest stderr\n")
            self.assertEqual(transport.read_cache("focprobe.exe-" + "0" * 16 + "-" + "1" * 16), b"FXCC fixture")
            ready = r"C:\foc\data\codemap\ready\focprobe.exe-" + "a" * 16
            self.assertEqual(transport.run([device._FOC, "generate", "--guest-x64-main", ready], {
                "FEX_MAXINST": "400", "FEX_ENABLECODECACHEVALIDATION": "1",
                "FEX_APP_DATA_LOCATION": "C:\\foc\\data\\",
            })[0], 0)
            return {"ok": True}

        fake_probe.run_series = series

        def run_partial(transport, original, version, out):
            self.assertEqual(original, payloads["original"])
            self.assertEqual(version, "ab" * 20)
            self.assertEqual(list(out.iterdir()), [])
            transport.put_probe(original)
            self.assertEqual(transport.run([device._PROBE], {
                "STRATOS_FOC_HALF": "1", "FEX_DISKCACHE": "0", "FEX_ENABLECODECACHINGWIP": "1",
            })[0], 0)
            transport.backup_pending_codemap()
            transport.restore_pending_codemap()
            return {"sample": "partial"}

        fake_partial.run_partial = run_partial

        def measure_probe(transport, report, out):
            self.assertTrue(report["ok"])
            status, output, elapsed = transport.timed_probe({
                "FEX_DISKCACHE": "1", "FEX_ENABLECODECACHINGWIP": "0",
                "FEX_SILENTLOG": "1", "STRATOS_FEX_AOT_PROBE": "0",
            })
            self.assertEqual((status, output, elapsed), (0, b"guest stdout\nguest stderr\n", 70_000_000))
            return {"samples": 1}

        fake_timing.measure = measure_probe
        modules = {"scripts.foc_probe": fake_probe, "scripts.foc_timing": fake_timing,
                   "scripts.foc_partial": fake_partial}
        with TemporaryDirectory() as tmp, patch.dict(sys.modules, modules):
            root = Path(tmp)
            out = root / "results"
            clock = root / "foc-clock"
            if measure:
                clock.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00" + bytes(44))
            with patch.object(device, "_CLOCK_BINARY", clock):
                ok = device.run(pico, root / "pair", out, wide=wide, large=large,
                                partial=partial, measure_timing=measure)
            return ok, {file.name: file.read_bytes() for file in out.iterdir()}

    def test_uses_private_prefix_and_preserves_original_registry(self):
        pico = FakePico()
        ok, files = self.exercise(pico)
        self.assertTrue(ok)
        self.assertTrue(pico.verified)
        self.assertEqual(json.loads(files["report.json"]), {"ok": True})
        state = json.loads(files["status.json"])
        self.assertEqual(state["registry_before"], state["registry_after"])
        self.assertTrue(state["cleanup"])
        self.assertEqual(pico.samples, 9)
        self.assertFalse(any('target="$trial/foc-clock"' in call for call in pico.calls))
        combined = "\n".join(pico.calls)
        for token in ('HOME="$trial/home"', 'WINEPREFIX="$trial/prefix"', "libmap_merge_shim.so",
                      "FEX_TSOENABLED=1", "FEX_VECTORTSOENABLED=1", "FEX_MEMCPYSETTSOENABLED=1",
                      'ln -s ../drive_c "$prefix/dosdevices/c:"', ".update-timestamp",
                      '"$proton/bin/wineserver" -f -p120', '"$proton/bin/wineserver" -w',
                      "'C:\\windows\\system32\\wineboot.exe'", '"$trial/.foc-owner"'):
            self.assertIn(token, combined)
        shutdown = next(call for call in pico.calls if '"$proton/bin/wineserver" -k' in call)
        self.assertIn('WINEPREFIX="$trial/prefix"', shutdown)
        self.assertLess(shutdown.rindex("server_matches"), shutdown.index('"$proton/bin/wineserver" -k'))
        self.assertTrue(all("sha256sum .wine/" in call for call in pico.calls if ".wine/" in call))
        dependencies = next(call for call in pico.calls if 'cp "$wine_pe/$name"' in call)
        for name in ("cryptbase.dll", "ole32.dll", "combase.dll", "oleaut32.dll"):
            self.assertIn(name, dependencies)

    def test_missing_stock_pe_fails_before_device_staging(self):
        pico = FakePico()
        pico.missing_pe = b"cryptbase.dll\nole32.dll\n"
        ok, files = self.exercise(pico)
        self.assertFalse(ok)
        self.assertIn("cryptbase.dll, ole32.dll", json.loads(files["status.json"])["failure"])
        self.assertFalse(any("mktemp -d foc-probe" in call for call in pico.calls))

    def test_optional_wide_selects_the_multi_page_fixture(self):
        ok, files = self.exercise(FakePico(), wide=True)
        self.assertTrue(ok)
        self.assertIn("report.json", files)

    def test_optional_large_can_measure_the_4096_target_fixture(self):
        ok, files = self.exercise(FakePico(), large=True, measure=True)
        self.assertTrue(ok)
        self.assertIn("timing", json.loads(files["report.json"]))

    def test_partial_has_a_separate_runner_and_never_installs_the_timer(self):
        pico = FakePico()
        ok, files = self.exercise(pico, partial=True)
        self.assertTrue(ok)
        self.assertEqual(json.loads(files["report.json"]), {"sample": "partial"})
        self.assertTrue(any("STRATOS_FOC_HALF=1" in call for call in pico.calls))
        self.assertFalse(any('target="$trial/foc-clock"' in call for call in pico.calls))
        with self.assertRaisesRegex(ValueError, "one FOC fixture"):
            device.run(pico, Path("pair"), Path("output"), wide=True, partial=True)
        with self.assertRaisesRegex(ValueError, "requires the wide probe"):
            device.run(pico, Path("pair"), Path("output"), partial=True, measure_timing=True)

    def test_partial_restores_only_consumed_probe_codemap(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            pico = FakePico()
            pico.private = lambda command: subprocess_run(
                ["sh", "-ec", command], cwd=root, check=True, capture_output=True,
            )
            transport = device.DeviceTransport(pico, partial=True)
            transport.folder = "foc-probe.aB12CD34"
            trial = root / transport.folder
            pending = trial / "prefix/drive_c/foc/data/codemap/new"
            pending.mkdir(parents=True)
            (trial / ".foc-owner").write_text(transport.token)
            entry = pending / ("focprobe.exe-" + "a" * 16 + ".123.bin")
            entry.write_bytes(b"pending code map")
            snapshot = transport.codemap_snapshot()
            transport.backup_pending_codemap()
            transport.restore_pending_codemap()
            self.assertEqual(transport.codemap_snapshot(), snapshot)
            entry.unlink()
            self.assertEqual(transport.codemap_snapshot(), b"")
            transport.restore_pending_codemap()
            self.assertEqual(transport.codemap_snapshot(), snapshot)
            entry.write_bytes(b"existing")
            with self.assertRaises(CalledProcessError):
                transport.restore_pending_codemap()
            self.assertEqual(entry.read_bytes(), b"existing")

    def test_half_environment_is_rejected_outside_partial(self):
        pico = FakePico()
        env = {"STRATOS_FOC_HALF": "1", "FEX_DISKCACHE": "0"}
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            device.DeviceTransport(pico).run([device._PROBE], env)
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            device.DeviceTransport(pico, partial=True).run([device._FOC], env)
        self.assertFalse(pico.calls)

    def test_measure_reports_only_a_local_quiet_wine_client_interval(self):
        pico = FakePico()
        ok, files = self.exercise(pico, wide=True, measure=True)
        self.assertTrue(ok)
        self.assertEqual(json.loads(files["report.json"])["timing"], {"samples": 1})
        timed = [call for call in pico.calls if "wine_timed_env FEX_" in call]
        self.assertEqual(len(timed), 1)
        command = timed[0]
        self.assertIn('wine_launch "$trial/foc-clock"', command)
        self.assertIn("unset LD_PRELOAD LD_LIBRARY_PATH", command)
        self.assertIn("/system/bin/env -i", command)
        self.assertNotIn("/proc/uptime", command)
        self.assertNotIn("/system/bin/date", command)
        start = command.index("wine_timed_env FEX_DISKCACHE=1")
        self.assertLess(command.rindex("server_matches", 0, start), start)
        self.assertLess(start, command.rindex("server_matches"))
        self.assertTrue(any('target="$trial/foc-clock"' in call and 'chmod 700 "$new"' in call
                            for call in pico.calls))
        self.assertEqual(json.loads(files["status.json"])["timing_cpu"], [
            {"elapsed_ns": 70_000_000, "user_ns": 20_000_000, "system_ns": 10_000_000,
             "max_rss_kib": 123456, "minor_faults": 234, "major_faults": 1, "sample": 1, "mode": "disk"}
        ])
        self.assertEqual(pico.samples, 11)

    def test_bad_device_clock_refuses_measurement_and_preserves_raw_marker(self):
        pico = FakePico()
        pico.clock_marker = b"FOC_NATIVE_TIME=7,70000000,20000000,10000000"
        ok, files = self.exercise(pico, wide=True, measure=True)
        self.assertFalse(ok)
        self.assertIn("Native timer status", json.loads(files["status.json"])["failure"])
        self.assertIn(pico.clock_marker, files["transport-failure.log"])
        self.assertEqual(json.loads(files["report.json"]), {"ok": True})

    def test_legacy_clock_marker_is_accepted_without_memory_fields(self):
        report = b"probe output\nFOC_NATIVE_TIME=0,70000000,20000000,10000000\n"
        output, timing = device._elapsed_time(report, 0)
        self.assertEqual(output, b"probe output")
        self.assertEqual(timing, {"elapsed_ns": 70_000_000, "user_ns": 20_000_000, "system_ns": 10_000_000})
        with self.assertRaisesRegex(ValueError, "complete native time marker"):
            device._elapsed_time(report.rstrip() + b",123456,234\n", 0)

    def test_measure_requires_wide_without_touching_device(self):
        pico = FakePico()
        with self.assertRaisesRegex(ValueError, "requires the wide probe"):
            device.run(pico, Path("pair"), Path("output"), measure_timing=True)
        self.assertFalse(pico.verified)

    def test_only_the_three_quiet_cache_modes_are_measured(self):
        pico = FakePico()
        transport = device.DeviceTransport(pico)
        transport.folder = "foc-probe.aB12CD34"
        env = {"FEX_SILENTLOG": "1", "STRATOS_FEX_AOT_PROBE": "0"}
        for disk, offline in (("0", "0"), ("1", "0"), ("0", "1")):
            with self.subTest(disk=disk, offline=offline):
                self.assertEqual(transport.timed_probe({
                    **env, "FEX_DISKCACHE": disk, "FEX_ENABLECODECACHINGWIP": offline,
                })[2], 70_000_000)
        with self.assertRaisesRegex(ValueError, "quiet"):
            transport.timed_probe({**env, "FEX_DISKCACHE": "1", "FEX_ENABLECODECACHINGWIP": "1"})
        self.assertEqual(pico.samples, 6)

    def test_code_map_snapshot_matches_host_ordering_and_empty_state(self):
        pico = FakePico()
        transport = device.DeviceTransport(pico)
        transport.folder = "foc-probe.aB12CD34"
        self.assertEqual(transport.codemap_snapshot(), b"")
        first = b"f" * 64
        second = b"0" * 64
        pico.codemap = second + b"  ./new/z.bin\n" + first + b"  ./new/a.bin\n"
        self.assertEqual(transport.codemap_snapshot(), first + b"  new/a.bin\n" + second + b"  new/z.bin\n")
        pico.codemap = b"invalid"
        with self.assertRaisesRegex(ValueError, "Malformed"):
            transport.codemap_snapshot()
        self.assertIn(".foc-owner", pico.calls[-1])

    def test_sleeping_headset_stops_before_staging(self):
        pico = FakePico()
        pico.awake = False
        ok, files = self.exercise(pico)
        self.assertFalse(ok)
        self.assertIn("awake", json.loads(files["status.json"])["failure"])
        self.assertFalse(any("mktemp" in call for call in pico.calls))

    def test_exit_mismatch_is_rejected_and_reported(self):
        pico = FakePico()
        pico.bad_exit = True
        ok, files = self.exercise(pico)
        self.assertFalse(ok)
        self.assertIn("could not be reconciled", json.loads(files["status.json"])["failure"])
        self.assertNotIn("report.json", files)
        self.assertEqual(pico.samples, 7)

    def test_cleanup_and_registry_are_success_conditions(self):
        pico = FakePico()
        pico.cleanup_status = 1
        pico.changed_registry = True
        ok, files = self.exercise(pico)
        self.assertFalse(ok)
        status = json.loads(files["status.json"])
        self.assertFalse(status["cleanup"])
        self.assertIn("registry digest changed", status["failure"])
        cleanup = next(call for call in pico.calls if 'rm -rf "$trial"' in call)
        self.assertLess(cleanup.index(".foc-owner"), cleanup.index(".wine-session"))
        self.assertLess(cleanup.index(".wine-session"), cleanup.index("pidof wineserver"))
        self.assertLess(cleanup.index("pidof wineserver"), cleanup.index('rm -rf "$trial"'))

    def test_uncertain_shutdown_leaves_private_directory_in_place(self):
        pico = FakePico()
        pico.shutdown_status = 1
        ok, files = self.exercise(pico)
        self.assertFalse(ok)
        status = json.loads(files["status.json"])
        self.assertFalse(status["wine_stopped"])
        self.assertIsNone(status["cleanup"])
        self.assertFalse(any('rm -rf "$trial"' in call for call in pico.calls))

    def test_path_and_environment_guards_run_before_device_calls(self):
        pico = FakePico()
        transport = device.DeviceTransport(pico)
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            transport.read_cache("../../system.reg")
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            transport.run([r"C:\windows\system32\cmd.exe"], {})
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            transport.run([device._FOC, "generate", "--guest-x64-main", r"Z:\unrelated"], {})
        with self.assertRaisesRegex(ValueError, "environment"):
            transport.run([device._PROBE], {"WINEPREFIX": "/tmp/foreign"})
        with self.assertRaisesRegex(ValueError, "environment"):
            transport.run([device._PROBE], {"FEX_APP_CACHE_LOCATION": "C:\\unrelated\\"})
        self.assertEqual(pico.calls, [])


if __name__ == "__main__":
    unittest.main()
