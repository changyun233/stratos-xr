from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts import boot_thread_faults as faults


class ThreadFaultTest(unittest.TestCase):
    def test_awk_extracts_task_fields_with_comm_delimiters(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/"10").mkdir()

            def stat(name,tid,ticks,minor,major):
                fields = ["S",*(["0"]*19)]
                fields[7], fields[9], fields[19] = str(minor),str(major),str(ticks)
                return f"{tid} ({name}) " + " ".join(fields) + "\n"

            (root/"10/stat").write_text(stat("game private",10,400,800,2))
            (root/"main").write_text(stat("main ) synthetic",10,400,510,0))
            (root/"worker").write_text(stat("ACE: WorkerThr )",18,410,95,0))
            (root/"pool").write_text(stat("wine_threadpool",20,411,220,4))
            result = subprocess.run(
                ["awk","-v","target=10","-v","ticks=400",faults.DEVICE_AWK.replace("/proc/",f"{directory}/"),
                 str(root/"main"),str(root/"worker"),str(root/"pool"),str(root/"no-longer-exists")],
                capture_output=True,text=True,check=True)
            self.assertEqual(result.stdout.splitlines(),
                             ["P0 800 2","T 10 400 main 510 0","T 18 410 worker 95 0",
                              "T 20 411 wine_threadpool 220 4","U 1","P1 800 2"])
            self.assertNotIn("synthetic",result.stdout)

    def test_role_counters_exclude_reused_renamed_and_vanished_tasks(self):
        before,after = faults.read_snapshots("""B 10.00
P0 100 1
T 10 1000 main 50 0
T 12 1001 worker 20 1
T 13 1002 worker 10 0
T 14 1003 worker 5 0
T 15 1004 worker 6 0
U 2
P1 120 1
E 10.10
B 15.00
P0 200 5
T 10 1000 main 70 0
T 12 1001 worker 50 2
T 13 1010 worker 200 0
T 15 1004 render 20 0
T 16 1005 worker 200 0
U 3
P1 230 8
E 15.10
""")
        report = faults.aggregate(before,after,10)
        self.assertEqual(report["role_deltas"]["worker"], {"tasks":1,"minor":30,"major":1})
        self.assertEqual(report["role_deltas"]["main"], {"tasks":1,"minor":20,"major":0})
        self.assertEqual(report["process_fault_bounds"], {"minor":[80,130],"major":[4,7]})
        self.assertEqual(report["unassigned_fault_bounds"], {"minor":[30,80],"major":[3,6]})
        self.assertEqual(report["unmatched"], {"vanished":1,"identity_or_role_changed":2,"new":1,
                                               "unreadable_before":2,"unreadable_after":3})
        self.assertNotIn("1010",str(report))

    def test_parser_rejects_duplicate_task_ids_and_missing_observations(self):
        transcript = "B 1.00\nP0 1 1\nT 10 6 main 1 1\nT 10 6 main 1 1\nU 0\nP1 1 1\nE 1.10\n"
        with self.assertRaisesRegex(ValueError,"Ambiguous task"):
            faults.read_snapshots(transcript)
        with self.assertRaisesRegex(ValueError,"Expected two"):
            faults.read_snapshots(transcript.replace("T 10 6 main 1 1\nT 10 6 main 1 1\n","T 10 6 main 1 1\n"))
