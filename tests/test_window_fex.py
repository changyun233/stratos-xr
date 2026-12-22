import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import window_fex as fex


class WindowFexTest(unittest.TestCase):
    desktop = (b"Exec=wine StratosUITest.exe\nmapMergeShim=1\nstratosWindow=1\n"
               b"envVars=FEX_MAXINST=500 FEX_APP_CONFIG=C:/stratos-xr/fex-window.json "
               b"LD_PRELOAD=libmap_merge_shim.so:libstratos_pages.so\n")
    binary = b"MZ".ljust(64) + b"Wine builtin DLL\0FEX_REUSEDEBUGBUFFER\0"

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.root = root
        self.target = root / fex.TARGET
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"test")
        for name, data in (("current", b"test"), ("window-current", self.binary)):
            lib = root / "build/fibers" / name / fex.BINARY
            lib.parent.mkdir(parents=True)
            lib.write_bytes(data)

        def shell(cmd, data=None):
            return subprocess.check_output(["sh", "-ec", cmd], cwd=root, input=data)

        mock = patch.multiple(fex, private=shell, ROOT=root)
        mock.start()
        self.addCleanup(mock.stop)

    def test_install_and_restore(self):
        fex.runtime("install")
        self.assertEqual(self.target.read_bytes(), self.binary)
        fex.runtime("restore")
        self.assertEqual(self.target.read_bytes(), b"test")

    def test_foreign_runtime_untouched(self):
        fex.runtime("install")
        self.target.write_bytes(b"changed")
        for action in ("install", "restore"):
            with self.assertRaises(subprocess.CalledProcessError):
                fex.runtime(action)
            self.assertEqual(self.target.read_bytes(), b"changed")

    def test_tuned_probe_keeps_view_and_original_separate(self):
        view = self.binary[:81] + b"SetSnapshotMapper"
        tuned = view + b"Tuned"
        for name, data in (("view-current", view), ("view-tuned-current", tuned)):
            lib = self.root / "build/fibers" / name / fex.BINARY
            lib.parent.mkdir(parents=True)
            lib.write_bytes(data)
        fex.runtime("install-view")
        with self.assertRaises(subprocess.CalledProcessError):
            fex.runtime("install-tuned")
        self.assertEqual(self.target.read_bytes(), view)
        fex.runtime("restore")
        fex.runtime("install-tuned")
        self.assertEqual(self.target.read_bytes(), tuned)
        with self.assertRaises(subprocess.CalledProcessError):
            fex.check_build("view")
        fex.runtime("restore")
        self.assertEqual(self.target.read_bytes(), b"test")
        fex.runtime("install-view")
        fex.check_build("view")

    def setup_lifetime(self):
        view = self.binary[:81] + b"SetSnapshotMapper"
        lifetime = view + b"Lifetime"
        for folder, binary in ((fex.BUILDS["view"], view), (fex.LIFETIME_BUILD, lifetime)):
            path = self.root / "build/fibers" / folder / fex.BINARY
            path.parent.mkdir(parents=True)
            path.write_bytes(binary)
        mock = patch.multiple(fex, VIEW_SHA256=fex.sha(view), LIFETIME_SHA256=fex.sha(lifetime))
        mock.start()
        self.addCleanup(mock.stop)
        return view, lifetime

    def test_lifetime_round_trip_preserves_profile_and_original(self):
        view, lifetime = self.setup_lifetime()
        base, desktop, _ = self.setup_profile()
        profile = base / "fex-view.json"
        profile.write_bytes(b"existing view settings")
        fex.runtime("install-view")
        save = self.root / fex.SAVE
        originals = {path: path.read_bytes() for path in [save / "original.dll", save / "original.dll.sha256"]}

        for _ in range(2):
            fex.runtime("install-lifetime")
            self.assertEqual(self.target.read_bytes(), lifetime)
            self.assertEqual((save / "installed").read_text().strip(), fex.sha(lifetime))
            fex.check_build("lifetime")
            with self.assertRaises(subprocess.CalledProcessError):
                fex.check_build("view")

        # A/B rollback needs the known view bytes and the candidate digest, not
        # the local candidate artifact itself.
        (self.root / "build/fibers" / fex.LIFETIME_BUILD / fex.BINARY).unlink()
        for _ in range(2):
            fex.runtime("restore-view")
            self.assertEqual(self.target.read_bytes(), view)
            self.assertEqual((save / "installed").read_text().strip(), fex.sha(view))
            fex.check_build("view")

        for backup, contents in originals.items():
            self.assertEqual(backup.read_bytes(), contents)
        self.assertEqual(desktop.read_bytes(), self.desktop)
        self.assertEqual(profile.read_bytes(), b"existing view settings")
        fex.runtime("restore")
        self.assertEqual(self.target.read_bytes(), b"test")

    def test_lifetime_only_switches_verified_view_and_recovers_interrupted_manifest(self):
        view, lifetime = self.setup_lifetime()
        with self.assertRaises(subprocess.CalledProcessError):
            fex.runtime("install-lifetime")
        self.assertEqual(self.target.read_bytes(), b"test")
        fex.runtime("install-view")
        save = self.root / fex.SAVE
        installed = save / "installed"

        self.target.write_bytes(lifetime)
        self.assertEqual(installed.read_text().strip(), fex.sha(view))
        fex.runtime("install-lifetime")
        self.assertEqual(installed.read_text().strip(), fex.sha(lifetime))
        self.target.write_bytes(view)
        fex.runtime("restore-view")
        self.assertEqual(installed.read_text().strip(), fex.sha(view))

        self.target.write_bytes(b"foreign emulator")
        for action in ("install-lifetime", "restore-view"):
            with self.assertRaises(subprocess.CalledProcessError):
                fex.runtime(action)
            self.assertEqual(self.target.read_bytes(), b"foreign emulator")

        self.target.write_bytes(view)
        (save / "original.dll").write_bytes(b"invalid backup")
        with self.assertRaises(subprocess.CalledProcessError):
            fex.runtime("install-lifetime")
        self.assertEqual(self.target.read_bytes(), view)

    def test_lifetime_rejects_unpinned_local_binary_before_device_access(self):
        view, lifetime = self.setup_lifetime()
        for folder, contents in ((fex.BUILDS["view"], view), (fex.LIFETIME_BUILD, lifetime)):
            path = self.root / "build/fibers" / folder / fex.BINARY
            path.write_bytes(contents + b"changed")
            with patch.object(fex, "private") as device:
                with self.assertRaisesRegex(ValueError, "emulator for the lifetime comparison"):
                    fex.runtime("install-lifetime")
                device.assert_not_called()
            path.write_bytes(contents)

    def test_helper_target_keeps_every_existing_setting(self):
        base, desktop, config = self.setup_profile()
        entry = fex.variant(desktop.read_bytes(), "view")
        expected = json.loads(config.read_bytes())
        expected["AppOverrides"]["FlightSimulator2024.exe"].update(
            DiskCacheFileMapping="1", DiskCachePath="C:/stratos-xr/fex-view/")
        baseline = (json.dumps(expected, indent=2) + "\n").encode()
        (base / "fex-view.json").write_bytes(baseline)
        for mib in (32, 64):
            new = fex.helper_profile(entry, mib)
            path = f"fex-helper-{mib}.json"
            self.assertEqual(new, entry.replace(b"fex-view.json", path.encode()))
            plan = json.loads((base / path).read_bytes())
            self.assertEqual(plan["AppOverrides"].pop("steamwebhelper.exe"),
                             {"JITBufferMaxSizeMiB": str(mib)})
            self.assertEqual(plan, expected)
        for mib in (8, True, 32.0, "64", 128):
            with self.assertRaises(ValueError):
                fex.helper_profile(entry, mib)
        self.assertEqual((base / "fex-view.json").read_bytes(), baseline)
        with self.assertRaises(ValueError):
            fex.helper_profile(entry + b"envVars=another\n", 32)
        (base / "fex-view.json").write_bytes(b'{}')
        with self.assertRaises(ValueError):
            fex.helper_profile(entry, 32)

    def test_helper_dll_can_return_to_lifetime_or_view(self):
        view, lifetime = self.setup_lifetime()
        dll = self.root / "build/fibers" / fex.HELPER_BUILD / fex.BINARY
        dll.parent.mkdir(parents=True)
        candidate = lifetime + b"Helper"
        dll.write_bytes(candidate)
        with patch.object(fex, "HELPER_SHA256", fex.sha(candidate)):
            fex.runtime("install-view")
            fex.runtime("install-lifetime")
            fex.runtime("install-helper")
            fex.check_build("helper")
            self.assertEqual(self.target.read_bytes(), candidate)
            with self.assertRaises(subprocess.CalledProcessError):
                fex.check_build("lifetime")
            fex.runtime("install-lifetime")
            self.assertEqual(self.target.read_bytes(), lifetime)
            fex.runtime("install-helper")
            dll.unlink()
            fex.runtime("restore-view")
            self.assertEqual(self.target.read_bytes(), view)
            fex.runtime("restore")
            self.assertEqual(self.target.read_bytes(), b"test")

    def setup_cache_stats(self):
        view, lifetime = self.setup_lifetime()
        helper = lifetime + b"Helper"
        stats = lifetime + fex.CACHE_STATS_MARKER
        helper_path = self.root / "build/fibers" / fex.HELPER_BUILD / fex.BINARY
        stats_path = self.root / "build" / fex.CACHE_STATS_BUILD / fex.BINARY
        for path, data in ((helper_path, helper), (stats_path, stats)):
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
        mock = patch.multiple(fex, HELPER_SHA256=fex.sha(helper), CACHE_STATS_SHA256=fex.sha(stats))
        mock.start()
        self.addCleanup(mock.stop)
        return view, lifetime, helper, stats, stats_path

    def test_l1_layout_requires_pinned_library_and_preserves_rollback(self):
        _, lifetime, _, stats, _ = self.setup_cache_stats()
        binary = self.root / "build" / fex.L1_LAYOUT_BUILD / fex.BINARY
        binary.parent.mkdir(parents=True)
        fex.runtime("install-view")
        fex.runtime("install-cache-stats")
        trial = lifetime + b"L1"
        with patch.object(fex, "L1_LAYOUT_SHA256", fex.sha(trial)):
            binary.write_bytes(lifetime)
            with self.assertRaises(ValueError):
                fex.runtime("install-l1-layout")
            self.assertEqual(self.target.read_bytes(), stats)
            binary.write_bytes(trial)
            fex.runtime("install-l1-layout")
            fex.check_build("l1-layout")
            self.assertEqual(self.target.read_bytes(), trial)
            binary.unlink()
            fex.runtime("install-lifetime")
            self.assertEqual(self.target.read_bytes(), lifetime)

    def test_collect_switches_to_lifetime_and_preserves_original_backup(self):
        _, lifetime = self.setup_lifetime()
        binary = self.root / "build" / fex.FEX_COLLECT_BUILD / fex.BINARY
        binary.parent.mkdir(parents=True)
        fex.runtime("install-view")
        fex.runtime("install-lifetime")
        backup = self.root / fex.SAVE / "original.dll"
        manifest = self.root / fex.SAVE / "original.dll.sha256"
        original = (backup.read_bytes(), manifest.read_bytes())
        candidate = lifetime + fex.FEX_COLLECT_MARKER
        for contents, digest in ((candidate + b"modified", fex.sha(candidate)),
                                 (lifetime, fex.sha(lifetime))):
            binary.write_bytes(contents)
            with patch.object(fex, "FEX_COLLECT_SHA256", digest), patch.object(fex, "private") as device:
                for run in (lambda: fex.runtime("install-collect"), lambda: fex.check_build("collect")):
                    with self.assertRaisesRegex(ValueError, "Unexpected collect emulator"):
                        run()
                device.assert_not_called()
        binary.write_bytes(candidate)
        with patch.object(fex, "FEX_COLLECT_SHA256", fex.sha(candidate)):
            for _ in range(2):
                fex.runtime("install-collect")
                fex.check_build("collect")
                self.assertEqual(self.target.read_bytes(), candidate)
            self.target.unlink()
            self.target.symlink_to(binary)
            with self.assertRaises(subprocess.CalledProcessError):
                fex.check_build("collect")
            self.target.unlink()
            self.target.write_bytes(candidate)
            binary.unlink()
            fex.runtime("install-lifetime")
            fex.check_build("lifetime")
            self.assertEqual(self.target.read_bytes(), lifetime)
            self.assertEqual((backup.read_bytes(), manifest.read_bytes()), original)
            fex.runtime("restore")
            self.assertEqual(self.target.read_bytes(), b"test")

    def test_core_lto_only_installs_from_lifetime_and_restores_without_local_candidate(self):
        view, lifetime = self.setup_lifetime()
        target = self.root / "build" / fex.CORE_LTO_BUILD / fex.BINARY
        target.parent.mkdir(parents=True)
        candidate = lifetime + b" Core LTO"
        target.write_bytes(candidate)
        with patch.object(fex, "CORE_LTO_SHA256", fex.sha(candidate)):
            fex.runtime("install-view")
            with self.assertRaises(subprocess.CalledProcessError):
                fex.runtime("install-core-lto")
            self.assertEqual(self.target.read_bytes(), view)
            fex.runtime("install-lifetime")
            save = self.root / fex.SAVE
            original = save / "original.dll"
            digest = save / "original.dll.sha256"
            saved = original.read_bytes(), digest.read_bytes()
            target.write_bytes(candidate + b" altered")
            with patch.object(fex, "private") as device, self.assertRaisesRegex(ValueError, "Unexpected core-lto emulator"):
                fex.runtime("install-core-lto")
            device.assert_not_called()
            target.write_bytes(candidate)
            fex.runtime("install-core-lto")
            fex.check_build("core-lto")
            with self.assertRaises(subprocess.CalledProcessError):
                fex.check_build("lifetime")
            self.assertEqual(self.target.read_bytes(), candidate)

            # Interrupted install already replaced the DLL and left the lifetime record.
            manifest = save / "installed"
            manifest.write_text(fex.sha(lifetime) + "\n")
            fex.runtime("install-core-lto")
            self.assertEqual(manifest.read_text().strip(), fex.sha(candidate))
            target.unlink()
            fex.runtime("install-lifetime")
            fex.check_build("lifetime")
            self.assertEqual(self.target.read_bytes(), lifetime)
            self.assertEqual((original.read_bytes(), digest.read_bytes()), saved)
            fex.runtime("restore")
            self.assertEqual(self.target.read_bytes(), b"test")

    def test_private_exec_requires_both_profile_and_exec_markers(self):
        _, lifetime = self.setup_lifetime()
        target = self.root / "build" / fex.EXEC_BUILD / fex.BINARY
        target.parent.mkdir(parents=True)
        for marker in (fex.PROFILE_ENV, fex.EXEC_ENV):
            bad = lifetime + marker + b"\0"
            target.write_bytes(bad)
            with patch.object(fex, "EXEC_SHA256", fex.sha(bad)), self.assertRaises(ValueError):
                fex.lifetime_binary("private-exec")
        candidate = lifetime + fex.PROFILE_ENV + b"\0" + fex.EXEC_ENV + b"\0"
        target.write_bytes(candidate)
        with patch.object(fex, "EXEC_SHA256", fex.sha(candidate)):
            fex.runtime("install-view")
            with self.assertRaises(subprocess.CalledProcessError):
                fex.runtime("install-private-exec")
            fex.runtime("install-lifetime")
            fex.runtime("install-private-exec")
            fex.check_build("private-exec")
            target.unlink()
            fex.runtime("install-lifetime")
            fex.check_build("lifetime")

    def test_causes_install_and_restore_requires_pinned_variant(self):
        _, lifetime = self.setup_lifetime()
        target = self.root / "build" / fex.CAUSES_BUILD / fex.BINARY
        target.parent.mkdir(parents=True)
        candidate = lifetime + fex.PROFILE_ENV + b"\0tests"
        target.write_bytes(candidate)
        with patch.object(fex, "CAUSES_SHA256", fex.sha(candidate)):
            fex.runtime("install-view")
            with self.assertRaises(subprocess.CalledProcessError):
                fex.runtime("install-profile-causes")
            fex.runtime("install-lifetime")
            fex.runtime("install-profile-causes")
            fex.check_build("profile-causes")
            target.write_bytes(candidate + b"wrong")
            with self.assertRaises(ValueError):
                fex.check_build("profile-causes")
            target.unlink()
            fex.runtime("install-lifetime")
            fex.check_build("lifetime")

    def test_profile_stats_needs_marker_lifetime_and_fresh_output(self):
        _, lifetime = self.setup_lifetime()
        target = self.root / "build" / fex.PROFILE_BUILD / fex.BINARY
        target.parent.mkdir(parents=True)
        candidate = lifetime + fex.PROFILE_ENV + b"\0"
        target.write_bytes(candidate)
        with patch.object(fex, "PROFILE_SHA256", fex.sha(candidate)):
            fex.runtime("install-view")
            with self.assertRaises(subprocess.CalledProcessError):
                fex.runtime("install-profile-stats")
            fex.runtime("install-lifetime")
            fex.runtime("install-profile-stats")
            fex.check_build("profile-stats")
            fex.require_new_profile()
            existing = self.root / fex.PROFILE_FILE
            existing.parent.mkdir(parents=True, exist_ok=True)
            existing.write_bytes(b"previous")
            with self.assertRaises(subprocess.CalledProcessError):
                fex.require_new_profile()
            self.assertEqual(existing.read_bytes(), b"previous")
            target.write_bytes(lifetime)
            with patch.object(fex, "PROFILE_SHA256", fex.sha(lifetime)), self.assertRaises(ValueError):
                fex.lifetime_binary("profile-stats")
            target.unlink()
            fex.runtime("install-lifetime")
            fex.check_build("lifetime")

    def test_link_stats_requires_both_markers_and_preserves_rollback(self):
        _, lifetime, _, stats, _ = self.setup_cache_stats()
        binary = self.root / "build" / fex.LINK_STATS_BUILD / fex.BINARY
        binary.parent.mkdir(parents=True)
        fex.runtime("install-view")
        fex.runtime("install-cache-stats")
        for data in (stats, lifetime + fex.LINK_STATS_MARKER):
            binary.write_bytes(data)
            with patch.object(fex, "LINK_STATS_SHA256", fex.sha(data)), self.assertRaises(ValueError):
                fex.runtime("install-link-stats")
            self.assertEqual(self.target.read_bytes(), stats)
        trial = stats + fex.LINK_STATS_MARKER
        binary.write_bytes(trial)
        with patch.object(fex, "LINK_STATS_SHA256", fex.sha(trial)):
            fex.runtime("install-link-stats")
            fex.check_build("link-stats")
            self.assertEqual(self.target.read_bytes(), trial)
            binary.unlink()
            fex.runtime("install-lifetime")
            self.assertEqual(self.target.read_bytes(), lifetime)

    def test_cache_stats_switches_both_ways_with_each_pinned_build(self):
        view, lifetime, helper, stats, stats_path = self.setup_cache_stats()
        fex.runtime("install-view")
        save = self.root / fex.SAVE
        original = save / "original.dll"
        original_digest = save / "original.dll.sha256"
        saved = (original.read_bytes(), original_digest.read_bytes())

        for action, mode, baseline in (("restore-view", "view", view),
                                       ("install-lifetime", "lifetime", lifetime),
                                       ("install-helper", "helper", helper)):
            with self.subTest(mode=mode):
                fex.runtime(action)
                self.assertEqual(self.target.read_bytes(), baseline)
                with self.assertRaises(subprocess.CalledProcessError):
                    fex.check_build("cache-stats")
                fex.runtime("install-cache-stats")
                fex.runtime("install-cache-stats")
                fex.check_build("cache-stats")
                self.assertEqual(self.target.read_bytes(), stats)
                self.assertEqual((save / "installed").read_text().strip(), fex.sha(stats))
                with self.assertRaises(subprocess.CalledProcessError):
                    fex.check_build(mode)

                stats_path.unlink()
                fex.runtime(action)
                self.assertEqual(self.target.read_bytes(), baseline)
                self.assertEqual((save / "installed").read_text().strip(), fex.sha(baseline))
                fex.check_build(mode)
                self.assertEqual((original.read_bytes(), original_digest.read_bytes()), saved)
                stats_path.write_bytes(stats)

        fex.runtime("install-cache-stats")
        fex.runtime("restore")
        self.assertEqual(self.target.read_bytes(), b"test")

    def test_cache_stats_rejects_unknown_target_marker_and_backup(self):
        view, _, _, stats, _ = self.setup_cache_stats()
        with self.assertRaises(subprocess.CalledProcessError):
            fex.runtime("install-cache-stats")
        self.assertEqual(self.target.read_bytes(), b"test")
        fex.runtime("install-view")
        save = self.root / fex.SAVE
        installed = save / "installed"

        self.target.write_bytes(stats)
        fex.runtime("install-cache-stats")
        self.assertEqual(installed.read_text().strip(), fex.sha(stats))
        self.target.write_bytes(view)
        fex.runtime("restore-view")
        self.assertEqual(installed.read_text().strip(), fex.sha(view))

        self.target.write_bytes(b"unknown target")
        with self.assertRaises(subprocess.CalledProcessError):
            fex.runtime("install-cache-stats")
        self.assertEqual(self.target.read_bytes(), b"unknown target")
        self.assertEqual(installed.read_text().strip(), fex.sha(view))
        self.target.write_bytes(view)
        installed.write_text("unknown marker\n")
        with self.assertRaises(subprocess.CalledProcessError):
            fex.runtime("install-cache-stats")
        self.assertEqual(self.target.read_bytes(), view)
        self.assertEqual(installed.read_text(), "unknown marker\n")
        installed.write_text(fex.sha(view) + "\n")
        backup = save / "original.dll"
        backup.write_bytes(b"unknown backup")
        with self.assertRaises(subprocess.CalledProcessError):
            fex.runtime("install-cache-stats")
        self.assertEqual(self.target.read_bytes(), view)
        self.assertEqual(backup.read_bytes(), b"unknown backup")

    def test_cache_stats_rejects_local_hash_or_diagnostic_marker_before_device_access(self):
        _, _, _, stats, stats_path = self.setup_cache_stats()
        for data, digest in ((stats + b"changed", fex.sha(stats)),
                             (stats.removesuffix(fex.CACHE_STATS_MARKER), None)):
            stats_path.write_bytes(data)
            with patch.object(fex, "CACHE_STATS_SHA256", digest or fex.sha(data)), \
                    patch.object(fex, "private") as device:
                with self.assertRaisesRegex(ValueError, "Unexpected cache-stats emulator"):
                    fex.runtime("install-cache-stats")
                with self.assertRaisesRegex(ValueError, "Unexpected cache-stats emulator"):
                    fex.check_build("cache-stats")
                device.assert_not_called()

    def test_profile(self):
        self.assertEqual(fex.variant(self.desktop), self.desktop.replace(b"fex-window", b"fex-reuse"))
        for marker in (b"stratosWindow=1", b"mapMergeShim=1", b"libstratos_pages.so", b"fex-window"):
            with self.assertRaises(ValueError):
                fex.variant(self.desktop.replace(marker, b""))
        with self.assertRaises(ValueError):
            fex.variant(self.desktop.replace(b"envVars=", b"envVars=FEX_REUSEDEBUGBUFFER=1 "))

    def setup_profile(self):
        root = self.root
        base = root / fex.BASE
        desktop = root / fex.SHORTCUT
        desktop.parent.mkdir(parents=True)
        desktop.write_bytes(self.desktop)
        base.mkdir()
        config = Path(__file__).resolve().parents[1] / "configs/fex-window.json"
        (root / "configs").mkdir()
        (root / "configs/fex-window.json").write_bytes(config.read_bytes())
        (base / "fex-window.json").write_bytes(config.read_bytes())
        return base, desktop, config

    def test_compact_profile_keeps_baseline_and_client_settings(self):
        base, desktop, config = self.setup_profile()
        fex.prepare("compact")
        fex.prepare("compact")
        self.assertEqual(desktop.read_bytes(), self.desktop)
        self.assertEqual((base / "fex-window.json").read_bytes(), config.read_bytes())
        copy = desktop.with_name("StratosCompact.desktop").read_bytes()
        self.assertNotIn(b"FEX_MAXINST=", copy)
        self.assertIn(b"FEX_APP_CONFIG=C:/stratos-xr/fex-compact.json", copy)
        settings = json.loads((base / "fex-compact.json").read_bytes())
        self.assertEqual(settings["Config"], {"DiskCache": "0", "MaxInst": "500"})
        self.assertEqual(list(settings["AppOverrides"]), ["FlightSimulator2024.exe"])
        game = settings["AppOverrides"]["FlightSimulator2024.exe"]
        self.assertEqual(game["MaxInst"], "128")
        self.assertEqual(game["DiskCachePath"], "C:/stratos-xr/fex-compact/")
        self.assertNotIn("ReuseDebugBuffer", game)
        self.assertTrue((base / "fex-compact").is_dir())

    def test_view_copies_once_and_never_shares_writes(self):
        base, desktop, config = self.setup_profile()
        lib = self.root / "build/fibers/view-current" / fex.BINARY
        lib.parent.mkdir(parents=True)
        lib.write_bytes(b"MZ".ljust(64) + b"Wine builtin DLL\0SetSnapshotMapper")
        fex.runtime("install-view")
        source = base / "fex-msfs/test.foz"
        source.parent.mkdir()
        source.write_bytes(b"original")
        link = source.with_name("link")
        link.symlink_to(source)
        with self.assertRaises(subprocess.CalledProcessError):
            fex.prepare("view")
        link.unlink()
        fex.prepare("view")
        copied = base / "fex-view/test.foz"
        self.assertEqual(copied.read_bytes(), source.read_bytes())
        copied.write_bytes(b"new cache")
        fex.prepare("view")
        self.assertEqual(copied.read_bytes(), b"new cache")
        self.assertEqual(source.read_bytes(), b"original")
        expected = json.loads(config.read_bytes())
        expected["AppOverrides"]["FlightSimulator2024.exe"].update(
            DiskCacheFileMapping="1", DiskCachePath="C:/stratos-xr/fex-view/")
        self.assertEqual(expected, json.loads((base / "fex-view.json").read_bytes()))
        self.assertEqual(desktop.with_name("StratosView.desktop").read_bytes(),
                         self.desktop.replace(b"fex-window", b"fex-view"))
        fex.runtime("restore")
        self.assertEqual(self.target.read_bytes(), b"test")

    def test_view_probe_requires_warm_mapping_and_bounded_file(self):
        with patch.object(subprocess, "check_output") as shell:
            for warm in (False, True):
                shell.return_value = f"Probe FOZ bytes: 65536\nRead-only probe views: {int(warm)}\n".encode()
                fex.check_view(warm)
                with self.assertRaises(ValueError):
                    fex.check_view(not warm)
            for size in (16, 65537):
                shell.return_value = f"Probe FOZ bytes: {size}\nRead-only probe views: 1\n".encode()
                with self.assertRaises(ValueError):
                    fex.check_view(True)
