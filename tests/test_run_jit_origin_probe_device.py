import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts import run_jit_origin_probe_device as device
from test_fex_profile_device import R, page
from test_jit_origin import capture
from test_jit_scope import fixture


def legacy(value=37):
    raw = bytearray(page(wine=84, value=value))
    struct.pack_into("<Q", raw, 32, 24_000_000)
    R.CAUSES_HEADER.pack_into(raw, R.CAUSES_OFFSET, R.CAUSES_MAGIC, 1, R.CAUSES_HEADER.size, *range(16))
    R.EXEC_HEADER.pack_into(raw, R.EXEC_OFFSET, R.EXEC_MAGIC, 1, R.EXEC_HEADER.size, *range(12))
    return bytes(raw)


class OriginDeviceProbeTest(unittest.TestCase):
    def setUp(self):
        self.pico = Mock()
        self.transport = device.ProbeTransport(self.pico)
        self.transport.folder = "foc-probe.Fake1234"

    def test_origin_and_legacy_use_exact_fields_and_pid(self):
        data = capture() + legacy()
        self.pico.private.return_value = SimpleNamespace(stdout=data)
        raw, decoded = self.transport.collect()
        self.assertEqual(raw, data)
        self.assertEqual(decoded["wine_pid"], 84)
        for bad in (data[:-1], capture(final=False) + legacy(), capture() + page(wine=85)):
            self.pico.private.return_value = SimpleNamespace(stdout=bad)
            with self.assertRaises(ValueError):
                self.transport.collect()

    def test_disposable_scope_probe_requires_exact_scope_and_same_legacy_attempts(self):
        transport = device.ProbeTransport(self.pico, scope=True)
        transport.folder = self.transport.folder
        page = bytearray(fixture())
        struct.pack_into("<Q", page, 16, 84)
        struct.pack_into("<Q", page, 24, 24_000_000)
        self.pico.private.return_value = SimpleNamespace(stdout=capture() + legacy(value=11) + page)
        _, origin = transport.collect()
        self.assertEqual(origin["wine_pid"], 84)
        self.assertEqual(transport.scope_capture, page)
        self.pico.private.return_value = SimpleNamespace(stdout=capture() + legacy(value=12) + page)
        with self.assertRaisesRegex(ValueError, "attempt"):
            transport.collect()

    def test_normal_thermal_statuses_and_frequency_changes_are_recorded(self):
        values = [
            {"status": str(status), "wakefulness": "Awake", "cpu5_cap_kHz": str(1900800 - status * 1000)}
            for status in (1, 2, 3, 4)
        ]
        self.pico.thermal.side_effect = values
        for status in (1, 2, 3):
            self.transport.sample(f"stage-{status}")
        with self.assertRaisesRegex(ValueError, "critical"):
            self.transport.sample("stage-4")
        self.assertEqual([entry["sample"] for entry in self.transport.thermal["thermal"]], values)

    def test_only_explicit_fixed_guest_and_strict_environment_supported(self):
        args = [device._GUEST]
        self.assertNotIn("STRATOS_FEX_JIT_ORIGIN", self.transport._allowed_environment([], {}, False))
        self.assertNotIn("STRATOS_FEX_JIT_ORIGIN", self.transport._allowed_environment(args, {}, True))
        allowed = self.transport._allowed_environment(args, {}, False)
        self.assertEqual(allowed["FEX_DISKCACHE"], {"0"})
        self.assertEqual(allowed["FEX_ENABLECODECACHINGWIP"], {"0"})
        self.assertEqual(allowed["STRATOS_FEX_JIT_ORIGIN"], {"1"})
        with patch.object(self.transport, "_invoke", return_value=(0, b"JIT-ORIGIN PROBE OK\n", None)) as invoke:
            self.transport.run_probe("1")
            invoke.assert_called_once_with(args, {**device._ENV, "STRATOS_ORIGIN_DLL": "1"}, "dll")


if __name__ == "__main__":
    unittest.main()
