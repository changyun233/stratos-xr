import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts import boot_compare, boot_video_frames as video


def line(time, frames, total, name="public_short", pid=10, size="3840x2160"):
    return (f"{time} {pid} ptr INFO stratoscodec gststratos.c:221:publish:<{name}> "
            f"hardware-output component=c2.qti.avc.decoder size={size} format=NV12 "
            f"standard=1 range=2 transfer=3 frames={frames} elapsed_us=1000000 total={total}\n")


class VideoFramesTest(unittest.TestCase):
    def test_awk_aggregates_increments_and_resets_without_exporting_names(self):
        fixture = (
            line("0:00:11.100000000",50,50)
            + line("0:00:12.110000000",60,110)
            + "Some unrelated account text and a machine identifier\n"
            + line("0:00:12.120000000",60,60,pid=13)
            + line("0:00:13.100000000",1,1)
            + line("0:00:14.100000000",47,47,name="another")
            + line("0:00:15.100000000",48,95,name="another",size="1920x1080")
        )
        result = subprocess.run(["awk","-v","pid=10","-v","skip=0","-v","terminated=1",video.FRAME_AWK],
                                input=fixture,capture_output=True,text=True,check=True)
        self.assertEqual(result.stdout.strip().split(), ["4","158","2","1","0","0","11100000000","14100000000"])
        self.assertNotIn("public_short",result.stdout)

    def test_awk_ignores_unproven_edge_lines(self):
        fixture = line("0:01:10.0",2,2)+line("0:01:11.0",3,5)+line("0:01:12.0",6,11)
        result = subprocess.run(["awk","-v","pid=10","-v","skip=1","-v","terminated=0",video.FRAME_AWK],
                                input=fixture,capture_output=True,text=True,check=True)
        self.assertEqual(result.stdout.strip().split(), ["1","3","1","0","0","0","71000000000","71000000000"])

    def test_report_uses_boottime_brackets_and_refuses_discontinuities(self):
        clock = boot_compare.Bounds(5000000000,5010000000)
        result = video.parse_observation("B 10.00 10.10\nE 40.11 40.29 4 158 2 1 0 0 11100000000 14100000000\n",clock)
        self.assertEqual(result["reported_frames"],158)
        self.assertEqual(result["observed_restarts"],1)
        self.assertEqual(result["log_report_span_ns"],3000000000)
        self.assertEqual(result["elapsed_ns"],[30000000001,30299999999])
        with self.assertRaises(ValueError):
            video.parse_observation("B 10.00 10.10\nE 40.11 40.29 4 158 2 1 1 0 11100000000 14100000000\n",clock)

    def test_device_command_uses_only_previously_audited_log(self):
        record = {"pid":10,"start_ticks":55,"build_id":"27379955"}
        audit = {"verified":True,"acceptance_issues":[],"scope":"wine-gstreamer","pid":10,"start_ticks":55,
                 "profile":"hwavc.abc123","plugin_inode":"123","strict_registry_audit":True,
                 "decoder":"c2.qti.avc.decoder","log_identity":"11:51","registry_identity":"11:23",
                 "log_size":512,"hardware_frames_reported":56,"hardware_output_records":4}
        for key in ("hardware_plugin_sha256","audio_plugin_sha256","audit_sha256","registry_sha256",
                    "log_head_sha256","gpu_color_sha256"):
            audit[key] = "a"*64
        command = video.device_command(record,audit,30)
        self.assertEqual(subprocess.run(["sh","-n"],input=command,text=True,check=False).returncode,0)
        self.assertIn("tail_digest",command)
        self.assertNotIn("/cmdline",command)
        self.assertNotIn("/environ",command)
        with self.assertRaises(ValueError):
            video.device_command(record,dict(audit,start_ticks=54),30)
        with self.assertRaises(ValueError):
            video.device_command(record,audit,5)

    def test_snapshot_reads_only_appended_bytes_and_rejects_a_changed_tail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            process = root/"10"
            process.mkdir()
            fields = ["S",*(["0"]*18),"888"]
            (process/"stat").write_text("10 (fake) "+" ".join(fields)+"\n")
            home = root/"files/imagefs/home"
            profile = home/"xuser-4"/"hwavc.a1b2c3"
            profile.mkdir(parents=True)
            (home/"xuser").symlink_to("./xuser-4")
            (profile.parent/".stratos-ui-test").touch()
            log = profile/"video-10.log"
            original = "x"*140+"\n"+line("0:00:11.10",50,50)
            log.write_text(original)
            inode = f"{log.stat().st_dev}:{log.stat().st_ino}"
            header = hashlib.sha256(original.encode()[:128]).hexdigest()
            args = ["example","10","888",profile.name,inode,header,"128"]

            def command(script, *extra):
                mapped = script.replace("/proc/$1/stat",str(process/"stat"))
                return subprocess.run(["sh","-c",mapped,*args,*extra],cwd=root,
                                      capture_output=True,text=True,check=False)

            start = command(video.START)
            self.assertEqual(start.returncode,0)
            checkpoint = start.stdout.split()
            with log.open("a") as stream:
                stream.write(line("0:00:12.1",50,100)+line("0:00:13.1",50,150))
            end = command(video.END,*checkpoint)
            self.assertEqual(end.returncode,0)
            self.assertEqual(end.stdout.split()[0:4],["2","100","1","0"])
            with log.open("r+b") as stream:
                stream.seek(len(original)-2)
                stream.write(b"9")
            self.assertNotEqual(command(video.END,*checkpoint).returncode,0)
