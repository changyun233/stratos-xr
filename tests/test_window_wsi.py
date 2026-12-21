import csv
import io
import unittest

from scripts.window_wsi import COLUMNS, read, summarize


def row(role, index=0, **changes):
    data = dict.fromkeys(COLUMNS, 0)
    data.update(role=role, start_ns=index*10**9, end_ns=(index+1)*10**9, first_request=index*2+1,
                last_request=index*2+2, requests=2, sync0=2, total_calls=2,
                total_ns=7_000_000, total_max_ns=4_000_000)
    if role == "queue":
        data.update(successful_present=2, mailbox=2, early_acquire_calls=1, early_acquire_ns=2_000_000,
                    early_acquire_max_ns=2_000_000)
    return data | changes


def stream(*rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    out.seek(0)
    return out


class SummaryTest(unittest.TestCase):
    def test_complete_intervals_only_with_independent_clocks(self):
        buf = stream(*(row(role, i, partial=int(i == 3)) for i in range(4)
                       for role in ("queue", "app", "waiter")))
        result = summarize(read(buf), 1, 4 * 10**9)
        self.assertEqual(result["queue"]["requests"], 4)
        self.assertEqual(result["queue"]["first_request"], 3)
        self.assertEqual(result["queue"]["requested_modes"], {"mailbox": 4})
        stats = result["queue"]["sites"]["early_acquire"]
        self.assertEqual(stats["ms_per_call"], 2)
        self.assertEqual(stats["ms_per_request"], 1)
        self.assertEqual(result["app"]["sites"]["total"]["ms_per_call"], 3.5)

    def test_incomplete_or_invalid_measurement(self):
        for bad in (row("other"), row("queue", sync1=1), row("queue", total_calls=1),
                    row("queue", total_max_ns=1), row("queue", mailbox=1),
                    row("queue", requests=-1), row("queue", start_ns=10**9)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                list(read(stream(bad)))
        for rows in ((row("app"), row("app", 2)), (row("queue"), row("queue")),
                     (row("queue", partial=1), row("queue", 1))):
            with self.assertRaises(ValueError):
                list(read(stream(*rows)))
        with self.assertRaises(ValueError):
            summarize(read(stream(row("app"), row("queue"))), 0, 10**9-1)
        with self.assertRaises(ValueError):
            list(read(io.StringIO("start_ns,end_ns\n0,2\n")))
