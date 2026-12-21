import contextlib
import io
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import window_color_test as color


class TestVulkanFilterProbes(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        for name in ("host-import/host-import", "color-filter/check",
                     "color-filter/auto/" + color.FILTER):
            target = self.root / "build" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(name.encode())
        self.work = color.BASE + "/hostimport.abc123"
        for key, value in {
            "ROOT": self.root, "HOST_IMPORT": color.sha(b"host-import/host-import"),
            "EXPECTED": {"check": color.sha(b"color-filter/check"),
                         "auto": color.sha(("color-filter/auto/" + color.FILTER).encode())}
        }.items():
            ctx = patch.object(color, key, value)
            ctx.start()
            self.addCleanup(ctx.stop)
        for name in ("private", "stage"):
            ctx = patch.object(color, name)
            setattr(self, name, ctx.start())
            self.addCleanup(ctx.stop)

    def test_filters_and_probe_use_same_private_driver(self):
        self.private.side_effect = [self.work.encode(), b"ok", (color.BASE + "/rawcolor.abc123").encode(), b"ok"]
        with contextlib.redirect_stdout(io.StringIO()):
            color.host_import()
            self.stage.assert_called_once_with(self.work + "/host-import", b"host-import/host-import")
            color.probe("auto", 12)
        host, raw = [c.args[0] for c in self.private.call_args_list[1::2]]
        for script in (host, raw):
            self.assertIn("adrenotools-Turnip_Gen8_V37/", script)
            self.assertIn(color.DRIVER, script)
            subprocess.run(["sh", "-n"], input=script, text=True, check=True)
        self.assertIn(color.HOST_IMPORT, host)
        self.assertIn("./host-import", host)
        self.assertIn('./check "$PWD/' + color.FILTER + '" 12 0', raw)

    def test_foreign_binary_never_reaches_device(self):
        (self.root / "build/host-import/host-import").write_bytes(b"other")
        with self.assertRaises(ValueError):
            color.host_import()
        self.private.assert_not_called()
        self.stage.assert_not_called()

    def test_private_path_required(self):
        self.private.return_value = b"/data/local/tmp/hostimport.abc123"
        with self.assertRaises(ValueError):
            color.host_import()
        self.stage.assert_not_called()
