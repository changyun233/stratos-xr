import unittest

from scripts.cmdpool_probe import HEADER, check, compare, expected_word_sum


TRIM_MARKER = "info:Window command pool trim: retained=16 freed=80 pending=4 untouched=92.\n"
BUILD = "info:vkd3d-proton - build: 96481048a3f793d9.\n"
ENABLE = "info:Window command pool trim enabled.\n"


def fixture(trim=False, witness=False, churn=False):
    rows = [f"# cmdpool-probe-v1,pid=80,requested_trim={int(trim)},witness={int(witness)},"
            f"churn={int(churn)},vendor=5143,device=0100,qpc_hz=10000000,init_ns=80", ",".join(HEADER)]
    serial = 0
    for step in range(41 if churn else 8):
        low = step % (4 if churn else 7) != 0
        phase = "low" if low else "reburst" if step else "burst"
        batches = [(phase, 4 if low else 96, 64)]
        if witness:
            batches.append(("witness", 1, 1))
        for name, lists, count in batches:
            serial += 1
            size = lists * count * 4096
            checksum = expected_word_sum(serial, size // 4)
            rows.append(f"{name},{step},{lists},{count},{size},{serial},{serial},1,2,3,4,5,6,7,{checksum}")
    rows.append(f"# ok,batches={serial}")
    log = BUILD + (ENABLE + TRIM_MARKER * (10 if churn else 1) if trim else "")
    return "\n".join(rows) + "\n", log


class CheckTest(unittest.TestCase):
    def test_word_sums_from_native_c_reference(self):
        self.assertEqual(expected_word_sum(1, 8), 19284357796)
        self.assertEqual(expected_word_sum(1, 6291456), 13510807831461664)
        self.assertEqual(expected_word_sum(2, 262144), 562947268425128)
        self.assertEqual(expected_word_sum(8, 6291456), 13510792143260672)
        self.assertEqual(expected_word_sum(82, 1024), 2201073186704)

    def test_off(self):
        result = check(*fixture()).summary
        self.assertEqual(result["trim_calls"], 0)
        self.assertEqual(result["verified_bytes"], 216 * 64 * 4096)

    def test_on_and_witness(self):
        result = check(*fixture(trim=True, witness=True)).summary
        self.assertEqual(result["trim_calls"], 1)
        self.assertEqual(result["freed_handles"], 80)
        self.assertEqual(result["verified_batches"], 16)

    def test_churn(self):
        self.assertEqual(check(*fixture(trim=True, churn=True)).summary["trim_calls"], 10)

    def test_word_sum_mismatch(self):
        report, log = fixture()
        with self.assertRaisesRegex(ValueError, "word_sum mismatch at fence 1"):
            check(report.replace("13510807831461664", "13510807831461665"), log)

    def test_pair_requires_same_schedule_and_adapter(self):
        baseline = check(*fixture())
        candidate = check(*fixture(trim=True))
        result = compare(baseline, candidate)
        self.assertEqual(result["matched_readback_batches"], 8)
        self.assertEqual(result["matched_readback_bytes"], 56623104)

        report, log = fixture(trim=True)
        other_adapter = check(report.replace("device=0100", "device=0101"), log)
        with self.assertRaisesRegex(ValueError, "matching adapter identifiers"):
            compare(baseline, other_adapter)
        with self.assertRaisesRegex(ValueError, "trim-off baseline"):
            compare(candidate, baseline)

    def test_missing_event(self):
        report, log = fixture(trim=True)
        with self.assertRaisesRegex(ValueError, "unexpected trim events"):
            check(report, log.replace(TRIM_MARKER, ""))

    def test_unfinished_and_bad_fence(self):
        report, log = fixture()
        with self.assertRaisesRegex(ValueError, "did not complete"):
            check(report.split("# ok")[0], log)
        with self.assertRaisesRegex(ValueError, "fence sequence"):
            check(report.replace(",25165824,1,1,", ",25165824,1,2,"), log)

    def test_native_reset_not_done(self):
        report, log = fixture()
        with self.assertRaisesRegex(ValueError, "unsuccessful"):
            check(report, log + "err: pending command lists awaiting execution from command allocator")


if __name__ == "__main__":
    unittest.main()
