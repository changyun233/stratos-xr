import json
import os
from pathlib import Path
import shlex
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import fex_profile_device as device


R = device.reader
WINE_PID = 834
FEX_STAMP = b"synthetic FEX file"
ANDROID = device.pico_boot.Identity(2073, 8888, 100, "27379955")
BEFORE = device.boot_compare.Bounds(110_000_000_000, 110_009_999_999)
AFTER = device.boot_compare.Bounds(110_010_000_000, 110_019_999_999)
BOOT = device.pico_boot.boot_record(device.pico_boot.observe(ANDROID, BEFORE), "warm")


def page(*, wine=WINE_PID, epoch=2, value=37):
    payload = bytearray(R.FILE_BYTES)
    R.HEADER.pack_into(payload, 0, R.MAGIC, 1, R.HEADER.size, R.FILE_BYTES, R.SHM_OFFSET,
                       wine, R.CAPACITY, 19_200_000, epoch, 1, 0, 0, 1, 1, *([0] * 12), 0)
    first = R.STOCK_HEADER.size
    R.STOCK_HEADER.pack_into(payload, R.SHM_OFFSET, 2, 2, R.SLOT.size, b"", first,
                             R.FILE_BYTES - R.SHM_OFFSET, 0)
    R.SLOT.pack_into(payload, R.SHM_OFFSET + first, 0, 17, *([value] * 12), 0)
    return bytes(payload)


def packet(payload, *, before=None, after=None):
    epoch = struct.unpack_from("<Q", payload, R.EPOCH_OFFSET)[0]
    return (struct.pack("<Q", epoch if before is None else before) + payload
            + struct.pack("<Q", epoch if after is None else after))


class WatchTest(unittest.TestCase):
    def test_rollup_preserves_swap_and_checks_identity(self):
        with patch.object(device.pico_boot, "read_identity", return_value=ANDROID) as identify, \
             patch.object(device.pico_boot, "shell", return_value=b"Pss: 123 kB\nSwapPss: 45 kB\n") as shell:
            self.assertEqual(device.memory_sample(["adb"], ANDROID), (123, 45))
            for raw in (b"Pss: 123 kB\n", b"Pss: 123 MB\nSwapPss: 45 kB\n",
                        b"Pss: 123 kB\nPss: 0 kB\nSwapPss: 0 kB\n"):
                shell.return_value = raw
                with self.assertRaises(ValueError):
                    device.memory_sample(["adb"], ANDROID)
            identify.return_value = device.pico_boot.Identity(2073, 9000, 100, "27379955")
            with self.assertRaisesRegex(ValueError, "Game changed"):
                device.memory_sample(["adb"], ANDROID)

    def test_watch_checks_profile_and_run_before_creating_output(self):
        with TemporaryDirectory() as directory, patch.object(device.pico_boot, "read_identity", return_value=ANDROID):
            dest = Path(directory) / "test"
            for mode, count, interval in (("profile-stats", 1, 2), ("oryon-recycle", 0, 2),
                                          ("oryon-10x", 1, 0)):
                with self.assertRaises(ValueError):
                    device.watch(["adb"], BOOT, WINE_PID, dest, mode, count, interval)
            with self.assertRaisesRegex(ValueError, "Stale"):
                device.watch(["adb"], BOOT | {"start_ticks": 9000}, WINE_PID, dest, "oryon-recycle", 1, 12)
            self.assertFalse(dest.exists())


class SnapshotTest(unittest.TestCase):
    def test_oryon_variants_require_decisions_and_correct_pid(self):
        raw = bytearray(page())
        R.CAUSES_HEADER.pack_into(raw, R.CAUSES_OFFSET, R.CAUSES_MAGIC, 1, R.CAUSES_HEADER.size, *range(16))
        for mode, digest in (("oryon-10x", device.fex.ORYON_10X_SHA256),
                             ("oryon-vol", device.fex.ORYON_VOL_SHA256),
                             ("oryon-recycle", device.fex.ORYON_RECYCLE_SHA256),
                             ("oryon-ir", device.fex.ORYON_IR_SHA256),
                             ("oryon-jit", device.fex.ORYON_JIT_SHA256)):
            self.assertIn(digest, device.snapshot_command(mode))
            with self.assertRaises(ValueError):
                device.decode(raw, WINE_PID, mode)
            active = raw.copy()
            R.EXEC_HEADER.pack_into(active, R.EXEC_OFFSET, R.EXEC_MAGIC, 1, R.EXEC_HEADER.size, *range(12))
            if mode in ("oryon-jit", "oryon-ir"):
                with self.assertRaises(ValueError):
                    device.decode(active, WINE_PID, mode)
                active[1024:1032] = b"STFXJIT1"
                with self.assertRaises(ValueError):
                    device.decode(active, WINE_PID, "oryon-10x")
            self.assertIn("exec_pages", device.decode(active, WINE_PID, mode))
            with self.assertRaises(ValueError):
                device.decode(active, WINE_PID + 1, mode)

    def test_private_decision_header(self):
        raw = bytearray(page())
        R.EXEC_HEADER.pack_into(raw, R.EXEC_OFFSET, R.EXEC_MAGIC, 1, R.EXEC_HEADER.size, *range(12))
        with self.assertRaises(ValueError):
            device.decode(raw, WINE_PID, "private-exec")
        R.CAUSES_HEADER.pack_into(raw, R.CAUSES_OFFSET, R.CAUSES_MAGIC, 1, R.CAUSES_HEADER.size, *range(16))
        result = device.decode(raw, WINE_PID, "private-exec")["exec_pages"]
        self.assertEqual((result["partial"], result["untracked_previous"]), (0, 10))
        raw[R.EXEC_OFFSET] ^= 1
        with self.assertRaises(ValueError):
            device.decode(raw, WINE_PID, "private-exec")

    def test_extended_profile_requires_matching_abi_and_dll(self):
        raw = bytearray(page())
        R.CAUSES_HEADER.pack_into(raw, R.CAUSES_OFFSET, R.CAUSES_MAGIC, 1, R.CAUSES_HEADER.size, *range(16))
        self.assertIn(device.fex.EXEC_SHA256, device.snapshot_command("private-exec"))
        self.assertNotIn(device.fex.CAUSES_SHA256, device.snapshot_command("private-exec"))
        with self.assertRaises(ValueError):
            device.decode(raw, WINE_PID, "private-exec")
        self.assertIn(device.fex.CAUSES_SHA256, device.snapshot_command("profile-causes"))
        self.assertNotIn(device.fex.PROFILE_SHA256, device.snapshot_command("profile-causes"))
        self.assertEqual(device.decode(raw, WINE_PID, "profile-causes")["causes"]["other_flush"], 15)
        for data, mode in ((page(), "profile-causes"), (raw, "profile-stats"), (page(), "lifetime")):
            with self.assertRaises(ValueError):
                device.decode(data, WINE_PID, mode)
        with self.assertRaises(ValueError):
            device.snapshot_command("lifetime")

    def test_three_reads_must_agree_and_be_even(self):
        current = page()
        replies = [packet(page(epoch=3)), packet(current, after=4), packet(current, before=4, after=4), packet(current)]
        with patch.object(device.pico_boot, "shell", side_effect=replies) as shell, patch.object(device.time, "sleep") as sleep:
            raw, counters = device.snapshot(["mock-adb"], WINE_PID)
        self.assertEqual(raw, current)
        self.assertEqual(counters["totals"]["jit_ticks"], 37)
        self.assertEqual(shell.call_count, 4)
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(shlex.split(shell.call_args.args[1])[:4], ["run-as", device.fex.APP, "sh", "-ec"])

    def test_persistently_dirty_page_has_bounded_retry(self):
        with patch.object(device.pico_boot, "shell", return_value=packet(page(epoch=1))) as shell, \
                patch.object(device.time, "sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "registration changed"):
                device.snapshot(["mock-adb"], WINE_PID)
        self.assertEqual(shell.call_count, 5)
        self.assertEqual(sleep.call_count, 5)

    def test_truncated_packet_and_mismatched_wine_pid_are_rejected(self):
        for data, message in ((packet(page())[:-1], "Truncated"), (packet(page(wine=835)), "Unexpected PID")):
            with self.subTest(message=message), patch.object(device.pico_boot, "shell", return_value=data) as shell, \
                    patch.object(device.time, "sleep") as sleep:
                with self.assertRaisesRegex(ValueError, message):
                    device.snapshot(["mock-adb"], WINE_PID)
                shell.assert_called_once()
                sleep.assert_not_called()


class CaptureTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "export.bin"
        self.payload = page()
        self.sidecar = self.path.with_suffix(".json")
        self.identity = self.enterContext(patch.object(device.pico_boot, "read_identity", side_effect=[ANDROID, ANDROID]))
        self.clock = self.enterContext(patch.object(device.pico_boot, "read_clock", side_effect=[BEFORE, AFTER]))
        self.snapshot = self.enterContext(patch.object(device, "snapshot", return_value=(self.payload, R.decode(self.payload))))

    def capture(self, boot=BOOT, target=None):
        return device.capture(["mock-adb"], boot, WINE_PID, self.path if target is None else target)

    def test_success_writes_digest_and_clock_bounds_for_same_launch(self):
        result = self.capture()
        sidecar = json.loads(self.sidecar.read_text())
        self.assertEqual(self.path.read_bytes(), self.payload)
        self.assertEqual(sidecar, {k: BOOT[k] for k in ("schema_version", "clock", "pid", "start_ticks", "build_id")} | {
            "before": {"earliest_ns": BEFORE.earliest_ns, "latest_ns": BEFORE.latest_ns},
            "after": {"earliest_ns": AFTER.earliest_ns, "latest_ns": AFTER.latest_ns},
            "wine_pid": WINE_PID, "sha256": device.fex.sha(self.payload),
        })
        self.assertEqual(result["totals"]["jit_ticks"], 37)
        self.assertEqual(self.identity.call_count, 2)
        self.assertEqual([p.name for p in sorted(self.path.parent.iterdir())], ["export.bin", "export.json"])

    def test_existing_paths_and_invalid_suffix_fail_before_sampling(self):
        for file in (self.path, self.sidecar):
            with self.subTest(file=file.suffix):
                file.write_bytes(b"existing")
                try:
                    with self.assertRaisesRegex(ValueError, "new .bin"):
                        self.capture()
                    self.assertEqual(file.read_bytes(), b"existing")
                finally:
                    file.unlink()
        with self.assertRaisesRegex(ValueError, "new .bin"):
            self.capture(target=self.path.with_suffix(".txt"))
        self.identity.assert_not_called()
        self.snapshot.assert_not_called()

    def test_launch_record_must_match_live_identity(self):
        self.identity.side_effect = None
        self.identity.return_value = ANDROID
        self.clock.side_effect = None
        self.clock.return_value = BEFORE
        for field, changed in (("start_ticks", 8889), ("build_id", "99"), ("clock", "wine-qpc"),
                               ("process_created", {"earliest_ns": 1, "latest_ns": 2}), ("pid", 2099)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Mismatched game launch"):
                self.capture(BOOT | {field: changed})
        self.snapshot.assert_not_called()
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_identity_recheck_timeout_and_clock_overlap_do_not_publish(self):
        new = device.pico_boot.Identity(ANDROID.pid, ANDROID.start_ticks + 1, ANDROID.ticks_per_second, ANDROID.build_id)
        for identities, observations in (([ANDROID, new], [BEFORE, AFTER]),
                                         ([ANDROID, ANDROID], [BEFORE, BEFORE])):
            with self.subTest(identities=identities, observations=observations):
                self.identity.side_effect = identities
                self.clock.side_effect = observations
                with self.assertRaisesRegex(ValueError, "Game process or clock changed"):
                    self.capture()
                self.assertEqual(list(self.path.parent.iterdir()), [])
        self.identity.side_effect = [ANDROID]
        self.clock.side_effect = [BEFORE]
        self.snapshot.side_effect = RuntimeError("Thread registration changed during sampling")
        with self.assertRaisesRegex(RuntimeError, "registration changed"):
            self.capture()
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_dangling_output_links_are_rejected_before_sampling(self):
        target = self.path.parent / "nonexistent"
        for file in (self.path, self.sidecar):
            with self.subTest(file=file.suffix):
                self.identity.reset_mock(side_effect=True)
                self.identity.side_effect = [ANDROID, ANDROID]
                self.clock.side_effect = [BEFORE, AFTER]
                self.snapshot.reset_mock()
                file.symlink_to(target)
                try:
                    with self.assertRaises(ValueError):
                        self.capture()
                    self.assertTrue(file.is_symlink())
                    self.assertFalse(target.exists())
                    self.assertFalse((self.sidecar if file == self.path else self.path).exists())
                    self.identity.assert_not_called()
                    self.snapshot.assert_not_called()
                finally:
                    file.unlink()

    def test_racing_destination_is_preserved_without_orphan_export(self):
        for competitor in (self.path, self.sidecar):
            with self.subTest(file=competitor.suffix):
                self.identity.side_effect = [ANDROID, ANDROID]
                self.clock.side_effect = [BEFORE, AFTER]

                def sample(adb, wine, mode):
                    competitor.write_bytes(b"concurrent writer")
                    return self.payload, R.decode(self.payload, wine)

                self.snapshot.side_effect = sample
                with self.assertRaises((FileExistsError, ValueError)):
                    self.capture()
                self.assertEqual(competitor.read_bytes(), b"concurrent writer")
                self.assertEqual(list(self.path.parent.iterdir()), [competitor])
                competitor.unlink()


@unittest.skipUnless(sys.platform == "linux", "synthetic prefix tests use Linux stat and rename tools")
class ShellTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        home = self.root / device.fex.HOME
        home.mkdir(parents=True)
        (home / ".stratos-ui-test").touch()
        (home.parent / "xuser").symlink_to("./xuser-4")
        self.profile = self.root / device.fex.PROFILE_FILE
        self.profile.parent.mkdir(parents=True)
        self.profile.write_bytes(page())
        (self.profile.parent / "MSFS2024.build").write_text("synthetic\n")
        self.target = self.root / device.fex.TARGET
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(FEX_STAMP)
        shortcut = self.root / device.fex.SHORTCUT
        shortcut.parent.mkdir(parents=True)
        shortcut.write_text("synthetic\n")
        self.saved = self.root / device.fex.SAVE
        self.saved.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ["PATH"])
        self.shell_program("ps", 'printf "%s\\n" "${MOCK_PROCESSES:-empty}"')
        self.shell_program("pidof", "exit 1")

    def shell_program(self, name, script):
        path = self.bin / name
        path.write_text("#!/bin/sh\nset -eu\n" + script + "\n")
        path.chmod(0o700)

    def local_shell(self, script):
        return subprocess.run(["/bin/sh", "-ec", script], cwd=self.root, env=self.env, check=True,
                              capture_output=True, timeout=5).stdout

    def fake_pico_shell(self, argv, command):
        launch = shlex.split(command)
        self.assertEqual(launch[:4], ["run-as", device.fex.APP, "sh", "-ec"])
        return self.local_shell(launch[4].replace(device.fex.PROFILE_SHA256, device.fex.sha(FEX_STAMP)))

    def fake_private(self, command, data=None):
        self.assertIsNone(data)
        return self.local_shell(device.fex.READY + command)

    def test_device_shell_validates_profile_and_candidate(self):
        with patch.object(device.pico_boot, "shell", side_effect=self.fake_pico_shell):
            self.assertEqual(device.snapshot(["mock-adb"], WINE_PID)[0], page())
            self.target.write_bytes(b"wrong candidate")
            with self.assertRaises(subprocess.CalledProcessError):
                device.snapshot(["mock-adb"], WINE_PID)
            self.target.write_bytes(FEX_STAMP)
            outside = self.root / "other.bin"
            self.profile.rename(outside)
            self.profile.symlink_to(outside)
            with self.assertRaises(subprocess.CalledProcessError):
                device.snapshot(["mock-adb"], WINE_PID)

    def test_same_bytes_from_a_new_inode_are_rejected(self):
        replacement = self.root / "replacement"
        replacement.write_bytes(page())
        self.shell_program("head", '/usr/bin/head "$@"\n/usr/bin/mv "$MOCK_REPLACEMENT" "$MOCK_PROFILE"')
        self.env.update(MOCK_REPLACEMENT=str(replacement), MOCK_PROFILE=str(self.profile))
        prior_inode = self.profile.stat().st_ino
        with patch.object(device.pico_boot, "shell", side_effect=self.fake_pico_shell):
            with self.assertRaises(subprocess.CalledProcessError):
                device.snapshot(["mock-adb"], WINE_PID)
        self.assertNotEqual(self.profile.stat().st_ino, prior_inode)
        self.assertEqual(self.profile.read_bytes(), page())

    def test_archive_keeps_existing_backups_and_rejects_active_session(self):
        previous = self.saved / "profile.keep"
        previous.mkdir()
        (previous / "counters.bin").write_bytes(b"earlier archive")
        with patch.object(device.fex, "check_build") as check_build, \
                patch.object(device.fex, "private", side_effect=self.fake_private):
            self.env["MOCK_PROCESSES"] = "FlightSimulator2024.exe"
            with self.assertRaises(subprocess.CalledProcessError):
                device.archive(WINE_PID)
            self.assertEqual(self.profile.read_bytes(), page())
            self.env.pop("MOCK_PROCESSES")
            self.assertEqual(device.archive(WINE_PID), device.fex.sha(page()))
            check_build.assert_called_with("profile-stats")
        self.assertFalse(self.profile.exists())
        backups = set(self.saved.iterdir()) - {previous}
        (new,) = backups
        self.assertTrue(new.name.startswith("profile."))
        self.assertEqual((new / "counters.bin").read_bytes(), page())
        self.assertEqual((previous / "counters.bin").read_bytes(), b"earlier archive")
        self.assertEqual(new.stat().st_mode & 0o777, 0o700)

    def test_archive_checks_pid_and_digest_before_moving(self):
        with patch.object(device.fex, "check_build"), \
                patch.object(device.fex, "private", side_effect=self.fake_private) as private:
            with self.assertRaisesRegex(ValueError, "Unexpected PID"):
                device.archive(WINE_PID + 1)
            private.assert_called_once()
            self.assertEqual(self.profile.read_bytes(), page())
        calls = 0

        def change_after_read(cmd):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.profile.write_bytes(page(value=55))
            return self.fake_private(cmd)

        with patch.object(device.fex, "check_build"), patch.object(device.fex, "private", side_effect=change_after_read):
            with self.assertRaises(subprocess.CalledProcessError):
                device.archive(WINE_PID)
        self.assertEqual(self.profile.read_bytes(), page(value=55))
        self.assertEqual(list(self.saved.iterdir()), [])

    def test_archive_checks_destination_digest_after_move(self):
        marker = self.root / "archive-was-corrupted"
        self.env["MOCK_ARCHIVE_TOUCHED"] = str(marker)
        self.shell_program("mv", '/usr/bin/mv "$@"\nfor dst do :; done\nprintf X >> "$dst"\n: > "$MOCK_ARCHIVE_TOUCHED"')
        with patch.object(device.fex, "check_build"), patch.object(device.fex, "private", side_effect=self.fake_private):
            with self.assertRaises(subprocess.CalledProcessError):
                device.archive(WINE_PID)
        self.assertTrue(marker.exists())


if __name__ == "__main__":
    unittest.main()
