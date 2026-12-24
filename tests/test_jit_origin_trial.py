import os
import json
from pathlib import Path
import shlex
from subprocess import run
import tempfile
import unittest
from unittest.mock import patch

from scripts import fex_profile_device, jit_origin, jit_origin_stages, jit_origin_trial as trial, pico_boot, xr_direct
from tests.test_fex_profile_device import page


class JitOriginTrialTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.prefix = self.root / "xuser-4"
        self.drive = self.prefix / ".wine/drive_c"
        self.target = self.drive / "windows/system32/libarm64ecfex.dll"
        self.target.parent.mkdir(parents=True)
        self.desktop = self.drive / "users/xuser/Desktop/StratosSteam.desktop"
        self.desktop.parent.mkdir(parents=True)
        self.desktop.write_bytes(b"original\n")
        self.target.write_bytes(b"baseline")
        self.saved = self.prefix / ".window-fex"
        self.saved.mkdir()
        self.baseline = trial.fex.sha(b"baseline")
        (self.saved / "installed").write_text(self.baseline + "\n")
        self.candidate = self.root / "candidate.dll"
        markers = (trial.OPT_IN.encode(), trial.fex.PROFILE_ENV, trial.fex.EXEC_ENV)
        self.candidate.write_bytes(b"MZ" + b"\0" * 62 + b"Wine builtin DLL\0" + b"\0".join(markers) + b"\0")
        self.pin = trial.fex.sha(self.candidate.read_bytes())
        self.counts = self.drive / "stratos-xr/window-jit-origin-v1.bin"
        self.counts.parent.mkdir()
        self.profile = self.counts.with_name("window-profile-stats-v1.bin")
        (self.root/"build").mkdir()
        self.stub = self.root / "bin"
        self.stub.mkdir()
        (self.stub / "pidof").write_text("#!/bin/sh\nexit 1\n")
        (self.stub / "pidof").chmod(0o755)
        repl = lambda s: s.replace(trial.fex.HOME, str(self.prefix)).replace(trial.fex.ORYON_10X_SHA256, self.baseline)
        patches = [
            patch.multiple(trial, CANDIDATE_SHA256=self.pin, _PATHS=repl(trial._PATHS),
                           _BASELINE=repl(trial._BASELINE), _OWNED=repl(trial._OWNED),
                           STEAM_LOG=repl(trial.STEAM_LOG)),
            patch.multiple(trial.fex, HOME=str(self.prefix), SAVE=str(self.saved),
                           ORYON_10X_SHA256=self.baseline, PROFILE_FILE=str(self.profile),
                           ROOT=self.root, private=self.private),
        ]
        for handle in patches:
            handle.start()
            self.addCleanup(handle.stop)

    def private(self, command, data=None):
        return run(["sh", "-ec", command], input=data, capture_output=True, check=True,
                   env={**os.environ, "PATH": str(self.stub) + ":" + os.environ["PATH"]}).stdout

    def test_stage_and_restore_keep_existing_install_marker(self):
        trial.stage(self.candidate)
        trial.publish_shortcut(b"diagnostic\n")
        self.counts.write_bytes(b"partial trial output")
        trial.restore()
        self.assertEqual(self.target.read_bytes(), b"baseline")
        self.assertEqual(self.desktop.read_bytes(), b"original\n")
        self.assertEqual((self.saved/"installed").read_text().strip(), self.baseline)
        recovered = tuple(self.saved.glob("jit-origin-unarchived.*/counters.bin"))
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0].read_bytes(), b"partial trial output")
        self.assertFalse((self.saved/"jit-origin").exists())

    def test_scope_deployment_preserves_origin_state_and_rehomes_both_partial_files(self):
        scoped = self.counts.with_name("window-jit-scope-v1.bin")
        variant = trial.Deployment("jit-scope", self.pin, str(scoped), str(self.counts), (trial.OPT_IN,))
        unrelated = self.saved / "jit-origin-unarchived.old"
        unrelated.mkdir()
        old = unrelated / "counters.bin"
        old.write_bytes(b"older unrelated capture")
        with patch.multiple(trial, STATE=str(self.saved / "jit-origin"), COUNTERS=str(self.counts)):
            trial.stage(self.candidate, variant=variant)
            trial.publish_shortcut(b"scope-only shortcut\n", variant=variant)
            scoped.write_bytes(b"partial scope")
            self.counts.write_bytes(b"partial origin")
            trial.restore(variant=variant)
        self.assertEqual(self.target.read_bytes(), b"baseline")
        self.assertEqual(self.desktop.read_bytes(), b"original\n")
        self.assertEqual(old.read_bytes(), b"older unrelated capture")
        self.assertEqual([p.read_bytes() for p in self.saved.glob("jit-scope-unarchived.*/counters.bin")],
                         [b"partial scope"])
        self.assertEqual([p.read_bytes() for p in self.saved.glob("jit-scope-unarchived.*/peer.bin")],
                         [b"partial origin"])

    def test_file_changes_from_another_session_are_preserved(self):
        from subprocess import CalledProcessError
        trial.stage(self.candidate)
        trial.publish_shortcut(b"diagnostic\n")
        self.desktop.write_bytes(b"another shortcut")
        with self.assertRaises(CalledProcessError):
            trial.restore()
        self.assertEqual(self.target.read_bytes(), b"baseline")
        self.assertEqual(self.desktop.read_bytes(), b"another shortcut")
        self.assertTrue((self.saved/"jit-origin/shortcut.before").exists())

    def test_wrong_pin_and_conflicting_startup_flags_are_rejected(self):
        self.candidate.write_bytes(b"wrong")
        with self.assertRaises(ValueError):
            trial.stage(self.candidate)
        self.assertEqual(self.target.read_bytes(), b"baseline")
        self.assertFalse((self.saved/"jit-origin").exists())
        self.assertTrue(xr_direct.parse_args(["--game-webview", "--jit-origin"]).jit_origin)
        for args in (["--jit-origin"], ["--game-webview", "--jit-origin", "--adb-cores", "all"],
                     ["--game-webview", "--jit-origin", "--dxgi-fps-limit", "12"]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                xr_direct.parse_args(args)

    def test_archive_requires_sync_and_final_counter_state(self):
        from subprocess import CalledProcessError
        trial.stage(self.candidate)
        trial.publish_shortcut(b"diagnostic\n")
        self.counts.write_bytes(bytes(trial.FILE_BYTES))
        with self.assertRaises(CalledProcessError):
            trial.archive(1, self.root/"archive.bin")
        (self.counts.parent/"steam.txt").write_text("shutdown-complete=1\n")
        with self.assertRaises(ValueError):
            trial.archive(1, self.root/"archive.bin")
        self.assertEqual(self.target.read_bytes(), self.candidate.read_bytes())

    def test_final_capture_archives_both_layouts_then_restores(self):
        trial.stage(self.candidate)
        trial.publish_shortcut(b"diagnostic\n")
        meaningful_size = jit_origin._HEADER.size + 3 * jit_origin._ROW.size
        final = jit_origin._HEADER.pack(jit_origin._MAGIC, 1, meaningful_size, 42, 24_000_000, 1, 1 << 63)
        self.counts.write_bytes(final.ljust(trial.FILE_BYTES, b"\0"))
        (self.counts.parent/"steam.txt").write_text("shutdown-complete=1\n")
        self.profile.write_bytes(b"legacy baseline-compatible")
        output = self.root / "build/origin.bin"
        guard = f'f={self.profile}\n'
        with patch.object(fex_profile_device, "VERIFY", guard), patch.object(fex_profile_device, "decode"), \
             patch.object(fex_profile_device, "archive", return_value=trial.fex.sha(self.profile.read_bytes())) as archive:
            trial.archive(42, output)
            archive.assert_called_once_with(42, "oryon-10x")
        self.assertEqual(self.target.read_bytes(), b"baseline")
        self.assertEqual(self.desktop.read_bytes(), b"original\n")
        self.assertEqual(output.read_bytes(), final.ljust(trial.FILE_BYTES, b"\0"))
        self.assertEqual(output.with_suffix(".profile.bin").read_bytes(), b"legacy baseline-compatible")
        self.assertFalse(self.counts.exists())

    def test_live_shell_returns_to_app_root_after_real_vr_home_check(self):
        app = self.root / "app"
        home = app / "files/imagefs/home"
        prefix = home / "xuser-4"
        game = prefix / ".wine/drive_c/stratos-xr"
        game.mkdir(parents=True)
        (game / "MSFS2024.build").write_text("27379955\n")
        (prefix / ".stratos-ui-test").touch()
        (home / "xuser").symlink_to("./xuser-4")
        launch = trial._app_command("cat files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr/MSFS2024.build")
        result = run(shlex.split(launch)[2:], cwd=app, capture_output=True, check=True)
        self.assertEqual(result.stdout, b"27379955\n")

    def test_live_verifier_uses_process_mapped_counters_and_pinned_layout(self):
        identity = pico_boot.Identity(123, 100, 100, "27379955")
        size = jit_origin._HEADER.size + 3 * jit_origin._ROW.size
        raw = jit_origin._HEADER.pack(jit_origin._MAGIC, 1, size, 42, 24_000_000, 0, 0)
        raw = raw.ljust(trial.FILE_BYTES, b"\0")
        with (
            patch.object(pico_boot, "read_identity", return_value=identity) as identify,
            patch.object(pico_boot, "shell") as shell,
            patch.object(trial, "_live_reads", return_value=(raw, raw)),
            patch.object(trial.time, "sleep"),
        ):
            trial.verify_live(123, wine_pid=42)
            command = shell.call_args.args[1]
            self.assertIn(trial.COUNTERS, command)
            self.assertIn(trial.fex.PROFILE_FILE, command)
            self.assertIn("STRATOS_FEX_EXEC_PAGES=1", command)
            self.assertIn("/proc/123/maps", command)
            self.assertEqual(identify.call_count, 2)
            with self.assertRaisesRegex(ValueError, "did not verify"):
                trial.verify_live(123, wine_pid=99)

    def test_standard_boot_record_allows_live_capture_and_closed_stage_analysis(self):
        trial.stage(self.candidate)
        trial.publish_shortcut(b"diagnostic\n")
        identity = pico_boot.Identity(123, 100, 100, "27379955")
        def window(n):
            return pico_boot.Bounds(n * 10_000_000, (n + 1) * 10_000_000 - 1)
        boot = pico_boot.boot_record(pico_boot.observe(identity, window(120)), "warm")
        self.assertNotIn("ticks_per_second", boot)

        def payload(finalized):
            size = jit_origin._HEADER.size + 3 * jit_origin._ROW.size
            state = 1 << 63 if finalized else 0
            return jit_origin._HEADER.pack(jit_origin._MAGIC, 1, size, 42, 24_000_000,
                                          finalized, state).ljust(trial.FILE_BYTES, b"\0")

        output = self.root / "build"
        with patch.object(pico_boot, "read_identity", return_value=identity), \
             patch.object(pico_boot, "read_clock", side_effect=[window(n) for n in (130, 131, 132, 139, 140, 160)]), \
             patch.object(trial, "_live_reads", return_value=(payload(0), payload(0))):
            trial.capture(["unused"], boot, 42, output/"first.bin")
            trial.mark_exit(["unused"], boot, 42, output/"exit.json")
            self.counts.write_bytes(payload(1))
            (self.counts.parent/"steam.txt").write_text("shutdown-complete=1\n")
            legacy = bytearray(page(wine=42))
            reader = fex_profile_device.reader
            header = list(reader.HEADER.unpack_from(legacy))
            header[7] = 24_000_000
            reader.HEADER.pack_into(legacy, 0, *header)
            reader.CAUSES_HEADER.pack_into(legacy, reader.CAUSES_OFFSET, reader.CAUSES_MAGIC, 1,
                                           reader.CAUSES_HEADER.size, *range(16))
            reader.EXEC_HEADER.pack_into(legacy, reader.EXEC_OFFSET, reader.EXEC_MAGIC, 1,
                                         reader.EXEC_HEADER.size, *range(12))
            self.profile.write_bytes(legacy)
            with patch.object(fex_profile_device, "VERIFY", f'f={self.profile}\n'), \
                 patch.object(fex_profile_device, "archive", return_value=trial.fex.sha(legacy)):
                trial.archive(42, output/"final.bin", adb=["unused"], boot=boot,
                              last_live=json.loads((output/"first.json").read_text()),
                              exit_mark=json.loads((output/"exit.json").read_text()),
                              close_proof="close=requested\ngame-wine-pid=42\ngame-exit=0\n")
        report = jit_origin_stages.analyze(output)
        self.assertEqual(report["identity"]["ticks_per_second"], 100)
        self.assertEqual(report["final_status"], "included")
        self.assertEqual([stage["to"] for stage in report["stages"]], ["first", "final"])
        self.assertGreater(report["stages"][-1]["elapsed_bounds_ns"]["min_ns"], 0)


if __name__ == "__main__":
    unittest.main()
