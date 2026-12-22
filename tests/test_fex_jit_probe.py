import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'tools/probes/fex-jit/report.py'
with patch.object(sys, 'path', [str(TOOL.parent), *sys.path]):
    REPORT = runpy.run_path(str(TOOL))

HEADER = REPORT['HEADER']
TITLE = REPORT['TITLE']
bank_oracle = REPORT['bank_oracle']
read = REPORT['read']
schedule = REPORT['schedule']
summarize = REPORT['summarize']


def fixture(tick_shift=0):
    rows = [TITLE, ','.join(HEADER)]
    for phase, index, passes, calls, total, weight in schedule():
        ticks = (1234 if phase == 'first' else 765) + tick_shift
        rows.append(f'{phase},{index},{passes},{calls},{ticks},1000000000,{total},{weight}')
    return '\n'.join([*rows, '# ok', ''])


class ReportTest(unittest.TestCase):
    def test_oracle_matches_native(self):
        with TemporaryDirectory() as folder:
            env = os.environ | {'FEX_JIT_PROBE_OUT': folder}
            subprocess.run([ROOT / 'scripts/build-fex-jit-probe.sh', '--host-only'], cwd=ROOT, env=env,
                           check=True, timeout=60)
            result = subprocess.run([Path(folder) / 'fex-jit-native'], check=True, capture_output=True,
                                    text=True, timeout=5)
        self.assertEqual(read(result.stdout)['verified_calls'], 344064)
        self.assertEqual(bank_oracle()[0], (3341778884546, 3320374644234443))
        self.assertEqual(bank_oracle()[-1], (3490187296351, 25066287772996112))

    def test_reject_truncated_wrong_schedule_and_wrong_result(self):
        for report in (fixture()[:-2], fixture().replace('first,0,', 'first,1,'),
                       fixture().replace('3320374644234443', '3320374644234444')):
            with self.subTest(report=report[:30]), self.assertRaises(ValueError):
                read(report)

    def test_reject_inconsistent_frequency_and_extra_batch(self):
        for report in (fixture().replace(',1000000000,', ',100000000,', 1),
                       fixture().replace('# ok\n', fixture().splitlines()[2] + '\n# ok\n')):
            with self.subTest(report=report[:30]), self.assertRaises(ValueError):
                read(report)

    def test_process_grouping_and_duplicate_rejection(self):
        with TemporaryDirectory() as folder:
            original = Path(folder) / 'a.csv'
            other = Path(folder) / 'b.csv'
            original.write_text(fixture(), encoding='ascii')
            other.write_text(fixture(tick_shift=1), encoding='ascii')
            with self.assertRaisesRegex(ValueError, 'duplicate capture'):
                summarize([['both', original, original]], 'native')
            result = summarize([['first', original], ['second', other]], 'native')
        self.assertEqual(result['groups']['first']['processes'], 1)
        self.assertEqual(result['groups']['second']['processes'], 1)
        self.assertIn('hot_median_ns_per_call', result['groups']['second']['ratio_to_baseline'])
        self.assertNotIn('first_minus_warm_ns_per_call', result['groups']['second']['ratio_to_baseline'])
        json.dumps(result)

    def run_blocks(self, *blocks):
        with TemporaryDirectory() as folder:
            args = [sys.executable, '-B', str(TOOL)]
            for block_number, (order, shifts) in enumerate(blocks):
                args.extend(('--block', order))
                for trial, shift in enumerate(shifts):
                    path = Path(folder) / f'{block_number}-{trial}.csv'
                    path.write_text(fixture(tick_shift=shift), encoding='ascii')
                    args.append(str(path))
            return subprocess.run(args, capture_output=True, text=True, timeout=10)

    def test_balanced_blocks_and_ratio_median(self):
        result = self.run_blocks(('ABBA', (0, -100, -90, 10)), ('BAAB', (100, 50, 60, 110)))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['groups']['baseline']['processes'], 4)
        self.assertEqual(report['groups']['candidate']['processes'], 4)
        self.assertEqual([block['order'] for block in report['blocks']], ['ABBA', 'BAAB'])
        metric = 'first_sweep_ns_per_call'
        first, second = 1139 / 1239, 1339 / 1289
        self.assertAlmostEqual(report['blocks'][0]['ratio_to_baseline'][metric], first)
        self.assertAlmostEqual(report['blocks'][1]['ratio_to_baseline'][metric], second)
        self.assertAlmostEqual(report['block_ratio_distribution'][metric]['median'], (first + second) / 2)

    def test_reject_unbalanced_blocks_and_duplicated_processes_across_blocks(self):
        invalid = self.run_blocks(('ABAB', (0, -100, -90, 10)))
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn('ABBA or BAAB', invalid.stderr)
        duplicate = self.run_blocks(('ABBA', (0, -100, -90, 10)), ('BAAB', (100, 50, 0, 110)))
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertIn('duplicate capture', duplicate.stderr)


if __name__ == '__main__':
    unittest.main()
