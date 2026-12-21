"""Offline checks for reading synthetic WSI CSV fixtures. No graphics API is called."""
import csv
import runpy
import sys
import tempfile
import unittest
from pathlib import Path

scripts = Path(__file__).resolve().parents[2]/"scripts"
sys.path.insert(0,str(scripts))
import window_wsi
check = runpy.run_path(str(scripts/"check-wsi-probe.py"))["report"]


class Evidence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.log = root/"probe.log"
        suffix = "9-1-600.csv"
        self.present = root/("window-present-"+suffix)
        self.summary = root/("window-wsi-"+suffix)
        self.log.write_text(
            "wsi-probe pid=9 size=1920x1080 sync=0 dxgi_buffers=3 warmup_s=2 sample_s=3\n"
            "wsi-probe phase=steady pid=9 first_request=10 last_request=13 present_s_ok=4 "
            "qpc_start_ns=5000000000 qpc_end_ns=8000000000 allocator_wait_calls=0 allocator_wait_ns=0\n"
            "wsi-probe result=0x00000000\n")
        self.present.write_text("present_count,timestamp_ns,width,height,buffer_width,buffer_height\n"+
            "".join(f"{seq},{t},1920,1080,1920,1080\n" for seq,t in enumerate(range(5*10**9,9*10**9,10**9),10)))
        with self.summary.open("w",newline="") as fp:
            writer = csv.DictWriter(fp,fieldnames=window_wsi.COLUMNS,restval=0)
            writer.writeheader()
            for role in ("app","queue"):
                writer.writerow(dict(role=role,start_ns=3800000000,end_ns=5200000000,
                                     first_request=7,last_request=10,requests=4,sync0=4,total_calls=4))
                writer.writerow(dict(role=role,start_ns=5200000000,end_ns=7800000000,
                                     first_request=11,last_request=13,requests=3,sync0=3,total_calls=3,
                                     successful_present=3 if role=="queue" else 0,mailbox=3 if role=="queue" else 0,
                                     early_acquire_calls=3,early_acquire_ns=9000000,early_acquire_max_ns=4000000))

    def test_steady_requests(self):
        result = check(self.log,self.present)
        self.assertEqual(result["wsi_slowest_quarter_fps"],1)
        self.assertEqual(result["roles"]["queue"]["requests"],3)
        self.assertEqual(result["roles"]["queue"]["sites"]["early_acquire"]["ms_per_call"],3)

    def test_missing_present(self):
        self.present.write_text(self.present.read_text().replace("12,7000000000,1920,1080,1920,1080\n",""))
        with self.assertRaises(ValueError):
            check(self.log,self.present)

    def test_wrong_geometry(self):
        self.present.write_text(self.present.read_text().replace(",1920,1080,",",1280,720,"))
        with self.assertRaises(ValueError):
            check(self.log,self.present)

    def test_failed_exit(self):
        self.log.write_text(self.log.read_text().replace("result=0x00000000","result=0x80004005"))
        with self.assertRaises(ValueError):
            check(self.log,self.present)


if __name__ == "__main__":
    unittest.main()
