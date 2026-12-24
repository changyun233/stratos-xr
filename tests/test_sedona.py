import unittest
from unittest.mock import patch

from scripts import sedona


class SedonaTest(unittest.TestCase):
    def setUp(self):
        self.row = ["0"] * 37
        self.row[:5] = ["S", "100", "12", "1", "8"]
        self.row[8:16] = ["2857ee6c", "31", "2", "1", "34.852886", "-111.783089",
                          "4828.803223", "225.589397"]
        self.row[19:21] = ["1.000753", "137900"]
        self.row[35] = "33"

    def test_menu_only(self):
        self.assertFalse(sedona.valid(self.row, "load"))
        self.row[9] = "32"
        self.assertTrue(sedona.valid(self.row, "load"))
        for index, value in ((4, "0"), (2, "0"), (29, "1"), (22, "1")):
            sample = self.row.copy()
            sample[index] = value
            self.assertFalse(sedona.valid(sample, "load"))

    def test_cockpit_requires_settled_scene(self):
        self.assertTrue(sedona.valid(self.row, "cockpit"))
        for index, value in ((8, "00000000"), (9, "32"), (11, "0"), (14, "5257.9"),
                             (19, "9"), (29, "1"), (31, "1"), (35, "1")):
            sample = self.row.copy()
            sample[index] = value
            self.assertFalse(sedona.valid(sample, "cockpit"))
        self.assertFalse(sedona.valid(self.row[:-1], "cockpit"))

    def test_vr_requires_explicit_selection(self):
        self.assertFalse(sedona.valid(self.row, "cockpit", True))
        self.row[22] = "1"
        self.assertTrue(sedona.valid(self.row, "cockpit", True))
        self.row[9] = "32"
        self.assertTrue(sedona.valid(self.row, "load", True))
        self.assertFalse(sedona.valid(self.row, "load"))

    def test_confirm_requires_vr_parked_noon_and_cockpit(self):
        self.row[22] = "1"
        self.row[21] = "43294.6"
        self.row[32] = "1"
        self.assertFalse(sedona.confirmed(self.row, True))
        self.row[9] = "2"
        self.assertTrue(sedona.confirmed(self.row, True))
        self.assertFalse(sedona.confirmed(self.row))
        for index, value in ((32, "0"), (21, "69658"), (29, "1")):
            sample = self.row.copy()
            sample[index] = value
            self.assertFalse(sedona.confirmed(sample, True))

    def test_no_command_on_partial_data(self):
        with patch("sys.argv", ["sedona", "cockpit"]), patch.object(sedona.vr, "device", return_value="42"), \
                patch.object(sedona, "run", return_value=[self.row] * 5) as run, patch("builtins.print"):
            with self.assertRaises(ValueError):
                sedona.main()
            run.assert_called_once_with("read", "42")
