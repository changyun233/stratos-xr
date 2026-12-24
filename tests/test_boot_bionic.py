import unittest
from unittest.mock import patch
from scripts import boot_bionic as bionic


class BionicSamples(unittest.TestCase):
    notes = "Build ID: abcd"
    listing = """
00001000 0000001c T fstat@@LIBC
00001000 0000001c T fstat64@@LIBC
00002000 0000001c T readlinkat@@LIBC
00003000 0000001c T read@@LIBC
00004000 0000001c T unrelated@@LIBC
"""

    def test_aliases_and_required_symbols(self):
        build, spans = bionic.parse_symbols(self.notes, self.listing)
        self.assertEqual(build, "abcd")
        self.assertEqual(len(spans), 3)
        self.assertEqual(spans[0x1000, 0x101c], "fstat")
        with self.assertRaises(ValueError):
            bionic.parse_symbols("", self.listing)
        with self.assertRaises(ValueError):
            bionic.parse_symbols(self.notes, self.listing.replace("readlinkat", "other"))

    @patch.object(bionic.subprocess, "run")
    def test_build_mismatch_and_counter_separation(self, run):
        library = bionic.parse_symbols(self.notes, self.listing)
        header = "event,role,symbol,n\n"
        run.return_value.stdout = header + "cache-misses,worker,mismatch,1\n"
        with self.assertRaises(ValueError):
            bionic.query("tp", "trace", 432, library)
        sql = run.call_args.args[0][-1]
        self.assertIn("coalesce(m.build_id,'')!='abcd'", sql)
        self.assertIn("p.pid=432", sql)
        run.return_value.stdout = header + "cache-misses,worker,readlinkat,2\ncpu-cycles,worker,readlinkat,7\n"
        result = bionic.query("tp", "trace", 432, library)
        self.assertEqual(result["cache-misses"]["worker"], {"readlinkat": 2})
        self.assertEqual(result["cpu-cycles"]["worker"], {"readlinkat": 7})
