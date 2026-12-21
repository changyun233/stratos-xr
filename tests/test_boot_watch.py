import os
from pathlib import Path
import subprocess
import tempfile
import unittest


WATCH = Path(__file__).resolve().parents[1] / "tools/android/watch-boot.sh"
DATA = ("files/imagefs/home/xuser/.wine/drive_c/users/xuser/AppData/Roaming/"
        "Microsoft Flight Simulator 2024")


@unittest.skipUnless(Path("/proc/self/schedstat").exists(), "Linux procfs required")
class BootWatchTest(unittest.TestCase):
    def sample(self, *, stale=False, partial=False):
        # Use the sampling shell itself as a short-lived target. No ADB required.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / DATA
            root.mkdir(parents=True)
            vfs = root / "VFSTimings.csv"
            report = root / "AsoboReport-RunningSession.txt"
            vfs.write_text("00s.123ms\tCommand list '1' in total took \t 0.1234 \t seconds.\n"
                           "01s.234ms\tCommand list '2' main execution took \t 1.0000 \t seconds.\n")
            report.write_bytes(b"FrameCount=12782\r\nAccount=private\r\n")
            if stale:
                for path in (vfs, report):
                    os.utime(path, (1, 1))
            if partial:
                vfs.unlink()
                report.write_bytes(b"FrameCount=")
            result = subprocess.run(["sh", "-c", r"""
                sleep() { exit 0; }
                ps() { printf '%s\n' "$$ C:\\StratosUI\\steamwebhelper.exe"; }
                watch=$1
                set -- "$$" "$(awk '/^btime /{print $2-60}' /proc/stat)"
                . "$watch"
            """, "test", str(WATCH)], cwd=tmp, check=True, capture_output=True,
                text=True, timeout=5)
            self.assertNotIn("private", result.stdout)
            header, data = result.stdout.splitlines()
            self.assertEqual(len(header.split()), len(data.split()))
            return dict(zip(header.split(), data.split()))

    def test_completed_mount_only(self):
        row = self.sample()
        self.assertEqual(row["vfs_done"], "1")
        self.assertEqual(row["vfs_last_s"], "0.1234")
        self.assertEqual(row["frame"], "12782")
        self.assertTrue(row["steam_anon_MiB"].isdigit())

    def test_stale_reports(self):
        row = self.sample(stale=True)
        for field in ("vfs_done", "vfs_last_s", "frame", "report_age_s"):
            self.assertEqual(row[field], "-")

    def test_files_being_recreated(self):
        row = self.sample(partial=True)
        self.assertEqual(row["vfs_done"], "-")
        self.assertEqual(row["frame"], "-")
