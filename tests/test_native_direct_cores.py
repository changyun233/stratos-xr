"""Host integration test for native turbo process scoping and affinity."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOKEN = "87e8d477c9af40d3"
GAME = r"Z:\MSFS2024\FlightSimulator2024.exe"


class DirectCoresTest(unittest.TestCase):
    @unittest.skipUnless(
        hasattr(os, "sched_getaffinity") and set(range(8)) <= os.sched_getaffinity(0),
        "requires Linux with CPUs 0 through 7 available",
    )
    def test_affinity_applies_only_to_tagged_game(self):
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / "direct-cores"
            subprocess.run(
                ["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                 ROOT / "tools/android/direct_cores.c", "-o", binary],
                check=True,
            )
            script = "import os,time; print(os.getpid(), flush=True); time.sleep(30)"
            env = dict(os.environ, STRATOS_ADB_RUN=TOKEN)
            # Same executable label and UID, with a marker from another run.
            with subprocess.Popen(
                [GAME, "-c", script], executable=sys.executable,
                env=dict(env, STRATOS_ADB_RUN=TOKEN + "a"), stdout=subprocess.PIPE,
            ) as unrelated:
                try:
                    self.assertEqual(int(unrelated.stdout.readline()), unrelated.pid)
                    original_mask = os.sched_getaffinity(unrelated.pid)
                    # The child resets its launch mask so both topology choices
                    # need a real sched_setaffinity call to satisfy the test.
                    child = (
                        "import os, time;"
                        "os.sched_setaffinity(0, set(range(8)));"
                        "print(os.getpid(), flush=True); time.sleep(30)"
                    )
                    with subprocess.Popen(
                        [binary, TOKEN, "/bin/bash", "-c",
                         'exec -a "$1" "$2" -c "$3"', "bash", GAME, sys.executable, child],
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    ) as supervisor:
                        try:
                            pid = int(supervisor.stdout.readline())
                            deadline = time.monotonic() + 4
                            accepted = (set(range(6)), {6, 7})
                            while os.sched_getaffinity(pid) not in accepted and time.monotonic() < deadline:
                                time.sleep(0.05)
                            self.assertIn(os.sched_getaffinity(pid), accepted)
                            self.assertEqual(os.sched_getaffinity(unrelated.pid), original_mask)
                            os.kill(pid, 15)
                            self.assertEqual(supervisor.wait(timeout=2), 143)
                            self.assertRegex(
                                supervisor.stderr.read(),
                                rb"stop game_threads=1 changes=[1-9][0-9]* failures=0",
                            )
                        finally:
                            if supervisor.poll() is None:
                                supervisor.terminate()
                finally:
                    unrelated.terminate()


if __name__ == "__main__":
    unittest.main()
