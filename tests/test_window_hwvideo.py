import unittest
from unittest.mock import patch

from scripts.window_hwvideo import hardware_plugin, render


class HardwareVideoProfile(unittest.TestCase):
    base = b"screenSize=1920x1080\r\nenvVars=A=1 VKD3D_WINDOW_PRESENT=1\r\n"
    directory = "/data/user/0/com.winlator.cmod/files/imagefs/home/xuser-4/hwavc.2GfVR1"
    ranks = "stratosh264dec:512,avdec_wmav1:512,avdec_wmav2:512,avdec_wmapro:512"

    def test_private_registry(self):
        result = render(self.base, self.directory, self.ranks)
        self.assertIn(b"STRATOS_CODEC_BINDER=1", result)
        self.assertIn(b"GST_PLUGIN_FEATURE_RANK=" + self.ranks.encode(), result)
        self.assertTrue(result.startswith(self.base[:-2] + b" "))
        self.assertTrue(result.endswith(b"\r\n"))
        for key, end in (("GST_REGISTRY", "registry.bin"), ("GST_PLUGIN_SYSTEM_PATH", "empty"),
                         ("GST_PLUGIN_PATH", "plugins")):
            for suffix in ("", "_1_0"):
                self.assertIn(f"{key}{suffix}={self.directory}/{end}".encode(), result.split())

    def test_normal_and_trace_plugins_are_distinct(self):
        for binary, trace in ((b"default", False), (b"raw-conversion stage=%s", True)):
            with patch("pathlib.Path.read_bytes", return_value=binary):
                self.assertEqual(hardware_plugin(trace), binary)
                with self.assertRaises(ValueError):
                    hardware_plugin(not trace)

    def test_converter_meta_is_opt_in_and_separate(self):
        meta = b"converter-meta in=%s"
        with patch("pathlib.Path.read_bytes", return_value=meta):
            self.assertEqual(hardware_plugin(conversion_meta=True), meta)
            for trace in (False, True):
                with self.assertRaises(ValueError):
                    hardware_plugin(trace)
            with self.assertRaises(ValueError):
                hardware_plugin(True, conversion_meta=True)
        for binary in (b"default", b"raw-conversion stage=%s", b"raw-conversion stage=%s" + meta):
            with patch("pathlib.Path.read_bytes", return_value=binary), self.assertRaises(ValueError):
                hardware_plugin(conversion_meta=True)

    def test_sparse_heap_requires_its_own_pinned_meta_module(self):
        from scripts import window_hwvideo as hw
        blob = b"converter-meta in=%s heap-sample 1 "
        with patch.object(hw, "HEAP_SHA256", hw.sha(blob)), \
                patch("pathlib.Path.read_bytes", return_value=blob):
            self.assertEqual(hw.hardware_plugin(conversion_meta=True, heap_sample=True), blob)
            with self.assertRaises(ValueError):
                hw.hardware_plugin(conversion_meta=True)
            with self.assertRaises(ValueError):
                hw.hardware_plugin(heap_sample=True)
            with patch("pathlib.Path.read_bytes", return_value=blob + b"x"), self.assertRaises(ValueError):
                hw.hardware_plugin(conversion_meta=True, heap_sample=True)
        normal = render(self.base, self.directory, self.ranks)
        sample = render(self.base, self.directory, self.ranks, heap_sample=True)
        self.assertEqual(sample.replace(b" STRATOS_HEAP_SAMPLE=1", b""), normal)
        with self.assertRaises(ValueError):
            render(self.base.replace(b"A=1", b"STRATOS_HEAP_SAMPLE=0"), self.directory, self.ranks)

    def test_color_filter_pinned_to_tested_module(self):
        from scripts import window_hwvideo as hw
        blob = (b"\x7fELF\x02\x01".ljust(18, b"\0") + b"\xb7\x00Adreno color 3840x2160 "
                b"stratos-gpu-frames gst_plugin_videoconvertscale_get_desc")
        with patch.object(hw, "COLOR_SHA256", hw.sha(blob)):
            with patch("pathlib.Path.read_bytes", return_value=blob):
                self.assertEqual(hw.color_filter(), blob)
            with patch("pathlib.Path.read_bytes", return_value=blob + b"foreign"), self.assertRaises(ValueError):
                hw.color_filter()
        with patch.object(hw, "COLOR_SHA256", hw.sha(blob[:30])), \
                patch("pathlib.Path.read_bytes", return_value=blob[:30]), self.assertRaises(ValueError):
            hw.color_filter()
        baseline = render(self.base, self.directory, self.ranks)
        self.assertEqual(render(self.base, self.directory, self.ranks, gpu_color=True),
                         baseline.replace(b"stratoscodec:4 ", b"stratoscodec:4,videoconvertscale:4 "))

    def test_reject_foreign_paths(self):
        for directory in ("/sdcard/hwavc.2GfVR1", self.directory.replace("-4", "-1"),
                          self.directory + "/../other", self.directory + " GST_DEBUG=6"):
            with self.assertRaises(ValueError):
                render(self.base, directory, self.ranks)

    def test_reject_other_selection_and_injection(self):
        for ranks in ("", "stratosh264dec:512", "stratosh264dec:512,avdec_h264:512",
                      self.ranks + ",avdec_h264:512", self.ranks + " GST_REGISTRY=/elsewhere",
                      self.ranks + "\n"):
            with self.assertRaises(ValueError):
                render(self.base, self.directory, ranks)

    def test_no_duplicate_gst_settings(self):
        for key in (b"GST_DEBUG", b"STRATOS_CODEC_BINDER", b"GST_PLUGIN_PATH_1_0"):
            with self.assertRaises(ValueError):
                render(self.base.replace(b"A=1", key + b"=0"), self.directory, self.ranks)
