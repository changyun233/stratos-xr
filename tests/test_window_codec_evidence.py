from copy import deepcopy
import subprocess
import unittest
from unittest.mock import Mock

from scripts import window_codec_evidence as evidence


PID = 1234
PROFILE = "/data/user/0/com.winlator.cmod/files/imagefs/home/xuser-4/hwavc.urA90P"
RANK = "stratosh264dec:512,avdec_wmav1:512,avdec_wmav2:512,avdec_wmapro:512"
HASHES = {"expected_plugin_sha256": "a" * 64, "expected_audio_sha256": "b" * 64, "expected_audit_sha256": "c" * 64}
OUTPUT = ("hardware-output component=c2.qti.avc.decoder size=1920x1080 format=NV12 "
          "standard=1 range=2 transfer=3 frames=12 elapsed_us=1000000 total=13")


def environment():
    values = {"ticks": "5600", "STRATOS_CODEC_BINDER": "1", "GST_REGISTRY_FORK": "no", "GST_DEBUG": "stratoscodec:4",
              "GST_DEBUG_FILE": f"{PROFILE}/video-%p.log", "GST_DEBUG_NO_COLOR": "1", "GST_PLUGIN_FEATURE_RANK": RANK}
    for suffix in ("", "_1_0"):
        values["GST_PLUGIN_SYSTEM_PATH" + suffix] = PROFILE + "/empty"
        values["GST_PLUGIN_PATH" + suffix] = PROFILE + "/plugins"
        values["GST_REGISTRY" + suffix] = PROFILE + "/registry.bin"
    return "".join(f"{key}={value}\n" for key, value in values.items()).encode()


def runtime(*, output=OUTPUT, inode=16, unsafe=0, software=0, errors=0):
    lines = [
        "plugin_inode=16", "registry_identity=1:32", f"registry_sha256={'d' * 64}",
        "log_identity=1:33", "log_size=800", f"log_head_sha256={'e' * 64}",
        f"mapping={inode} {PROFILE.replace('/data/user/0/', '/data/data/')}/plugins/libgststratos.so",
        f"unsafe_maps={unsafe}", "strict_audit=1", f"software_logs={software}", f"codec_errors={errors}",
    ]
    if output is not None:
        lines.append("output=" + output)
    return ("\n".join(lines) + "\n").encode()


class WindowCodecEvidenceTest(unittest.TestCase):
    def collect(self, outputs):
        device = Mock(side_effect=outputs)
        return evidence.collect_codec_evidence(PID, device, **HASHES), device

    def test_requires_actual_profile_registry_mapping_and_hardware_frames(self):
        report, device = self.collect([environment(), runtime(), environment()])
        self.assertTrue(report["verified"])
        self.assertEqual(report["acceptance_issues"], [])
        self.assertEqual(report["pid"], PID)
        self.assertEqual(report["start_ticks"], 5600)
        self.assertEqual(report["hardware_frames_reported"], 12)
        self.assertEqual(report["hardware_output_records"], 1)
        self.assertTrue(report["strict_registry_audit"])
        self.assertEqual(report["scope"], "wine-gstreamer")
        command = device.call_args_list[1].args[0]
        self.assertIn("GST_REGISTRY_UPDATE=no", command)
        self.assertIn("./audit >/dev/null 2>&1", command)
        self.assertIn("/proc/1234/maps", command)
        self.assertIn("video-1234.log", command)

    def test_rejects_stock_environment_or_any_fallback_rank(self):
        for raw in (environment().replace(f"{PROFILE}/plugins".encode(), b"/stock/plugins"),
                    environment().replace(RANK.encode(), f"{RANK},avdec_h264:0".encode()),
                    environment() + b"unexpected_setting=1\n"):
            with self.subTest(raw=raw):
                report, device = self.collect([raw])
                self.assertFalse(report["verified"])
                self.assertTrue(report["acceptance_issues"])
                self.assertEqual(device.call_count, 1)

    def test_rejects_codec_name_without_actual_frames_and_soft_or_error_signs(self):
        for raw in (runtime(output=None), runtime(output=OUTPUT.replace("frames=12", "frames=0")),
                    runtime(output=OUTPUT.replace("c2.qti.avc.decoder", "c2.android.avc.decoder")),
                    runtime(unsafe=1), runtime(software=1), runtime(errors=1), runtime(inode=999)):
            with self.subTest(raw=raw):
                report, _ = self.collect([environment(), raw, environment()])
                self.assertFalse(report["verified"])
                self.assertTrue(report["acceptance_issues"])

    def test_rejects_start_tick_change_and_evidence_replacement(self):
        report, _ = self.collect([environment(), runtime(), environment().replace(b"ticks=5600", b"ticks=5601")])
        self.assertFalse(report["verified"])
        self.assertIn("changed", report["acceptance_issues"][0])
        before, _ = self.collect([environment(), runtime(), environment()])
        after = deepcopy(before)
        after["hardware_frames_reported"] += 1
        self.assertEqual(evidence.compare_codec_evidence(before, after), [])
        after["log_identity"] = "2:99"
        after["log_size"] -= 1
        self.assertEqual(len(evidence.compare_codec_evidence(before, after)), 2)

    def test_awk_exports_only_structured_logs_from_selected_pid(self):
        _, device = self.collect([environment(), runtime(), environment()])
        script = device.call_args_list[1].args[0]
        start = script.index("awk -v pid=1234")
        end = script.index(" <&3", start)
        logs = (f"0:00:00.000000000 1234 0x123 INFO stratoscodec gststratos.c:217:publish:<stratos0> {OUTPUT}\n"
                f"0:00:00.000000001 1235 0x123 INFO stratoscodec gststratos.c:217:publish:<stratos0> {OUTPUT}\n"
                "0:00:00.000000002 1234 0x123 INFO unrelated-category unrelated synthetic-private-marker\n")
        lines = subprocess.check_output(["sh", "-ec", script[start:end]], input=logs.encode()).decode().splitlines()
        self.assertEqual(lines, ["output=" + OUTPUT, "software_logs=0", "codec_errors=0"])

    def test_environment_filter_ignores_unrelated_values_and_embedded_newlines(self):
        _, device = self.collect([environment(), runtime(), environment()])
        script = device.call_args_list[0].args[0]
        start = script.index("tr '")
        end = script.index('\ntest "$(start_ticks)"', start)
        filter_script = script[start:end].replace(f"< /proc/{PID}/environ", "")
        source = (b"UNRELATED=redacted-value\nGST_PLUGIN_PATH_1_0=pretend-path\0"
                  b"GST_REGISTRY_FORK=no\0MEDIACONV_VIDEO_DUMP_FILE=redacted-path\0")
        lines = subprocess.check_output(["sh", "-ec", filter_script], input=source).decode().splitlines()
        self.assertEqual(lines, ["GST_REGISTRY_FORK=no", "unexpected_setting=1"])


if __name__ == "__main__":
    unittest.main()
