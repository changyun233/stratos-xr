from pathlib import Path
import subprocess
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/android/window-focus.sh"
TASK = "topResumedActivity=ActivityRecord{test u0 com.winlator.cmod/.XServerDisplayActivity t95}"
DOCK = "com.picoxr.systemui/com.picoxr.systemui.dock.DockActivity"
GAME = "com.winlator.cmod/com.winlator.cmod.XServerDisplayActivity"


class FocusTests(unittest.TestCase):
    def invoke(self, focus=DOCK, task=TASK, active="17222"):
        return subprocess.run(["bash", "-c", r"""
            task_text=$2; current=$3; game_pid=$4; script=$1
            dumpsys() {
                if [[ $1 == activity ]]; then echo "$task_text"; else
                    echo "mCurrentFocus=Window{123 u0 $current}"
                fi
            }
            ps() { echo "$game_pid C:\MSFS2024\FlightSimulator2024.exe"; }
            am() { echo "requested $*"; }
            sleep() { :; }
            function run-as { echo state; }
            set -- 17222
            . "$script"
        """, "test", str(SCRIPT), task, focus, active], capture_output=True, text=True, timeout=3)

    def test_request_only_from_dock_or_launcher(self):
        for focus in (DOCK, "com.picoxr.launcher/.MainActivity"):
            r = self.invoke(focus)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.count("requested task focus 95"), 1)
        result = self.invoke(GAME)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("requested", result.stdout)

    def test_decline_unknown_or_ambiguous(self):
        for args in ({"task": ""}, {"task": TASK + "\n" + TASK}, {"focus": "com.other/.Main"},
                     {"focus": "com.picoxr.systemui/.Dialog"}, {"active": "555"}):
            result = self.invoke(**args)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("requested", result.stdout)
