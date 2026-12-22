#!/usr/bin/env python3
"""Validate synthetic guest results with an independent ordinary-integer oracle."""
import argparse
import csv
from functools import cache
import json
from pathlib import Path
from statistics import mean, median

from fex_jit_spec import BANKS, LEAVES_PER_BANK, LANES, HOT_BATCHES, HOT_PASSES, MASK, operands

TITLE = '# fex-jit-probe-v1'
HEADER = ('phase', 'index', 'passes', 'calls', 'ticks', 'ticks_per_second', 'sum', 'weighted_sum')


@cache
def bank_oracle():
    result = [[0, 0] for _ in range(BANKS)]
    for index, params in enumerate(operands()):
        bank = index // LEAVES_PER_BANK
        for lane, (add, div, shift, bit, sub, mul, shr, div2, mul2) in enumerate(params):
            value = (0x21658A11 + 10007 * index + 700001 * lane + add) % (MASK + 1)
            quotient, remainder = divmod(value, div)
            shifted = (quotient + value * (2**shift)) % (MASK + 1)
            if (value // (2**bit)) % 2 == 1:
                adjusted = shifted + value // (2**shr) - sub
            else:
                adjusted = shifted ^ (remainder * mul)
            mixed = (adjusted % (MASK + 1)) ^ (value // (2**shr))
            answer = (mixed + (mixed // div2) * mul2) % (MASK + 1)
            result[bank][0] += answer
            result[bank][1] += answer * (index * LANES + lane + 1)
    return tuple(tuple(bank) for bank in result)


def schedule():
    yield 'clock', 0, 128, 0, 0, 0
    banks = bank_oracle()
    for index, (total, weight) in enumerate(banks):
        for phase in ('first', 'warm'):
            yield phase, index, 1, LEAVES_PER_BANK * LANES, total, weight
    total = sum(x[0] for x in banks) * HOT_PASSES
    weight = sum(x[1] for x in banks) * HOT_PASSES
    for batch in range(HOT_BATCHES):
        yield 'hot', batch, HOT_PASSES, HOT_PASSES * BANKS * LEAVES_PER_BANK * LANES, total, weight


def read(contents):
    lines = contents.splitlines()
    if not contents.endswith('\n') or len(lines) < 3 or lines[0] != TITLE or lines[-1] != '# ok':
        raise ValueError('missing complete probe header or completion marker')
    parser = csv.reader(lines[1:-1], strict=True)
    if tuple(next(parser)) != HEADER:
        raise ValueError('unexpected probe columns')
    frequency = None
    batches = []
    for row, expected in zip(parser, schedule(), strict=True):
        if len(row) != len(HEADER) or any(not field.isascii() or not field.isdecimal() for field in row[1:]):
            raise ValueError('non-numeric field or wrong column count')
        phase = row[0]
        index, passes, calls, ticks, hz, total, weight = map(int, row[1:])
        if (phase, index, passes, calls, total, weight) != expected:
            raise ValueError(f'workload or oracle mismatch in {phase} {index}')
        if not 0 < hz <= 2**64 - 1 or not 0 < ticks <= 2**64 - 1 or frequency not in (None, hz):
            raise ValueError('invalid timing or changing timer frequency')
        frequency = hz
        batches.append({'phase': phase, 'index': index, 'passes': passes, 'calls': calls, 'ticks': ticks,
                        'elapsed_ns': ticks * 1_000_000_000 / hz})
    cold_ns = [s['elapsed_ns'] for s in batches if s['phase'] == 'first']
    warm_ns = [s['elapsed_ns'] for s in batches if s['phase'] == 'warm']
    hot_ns = [s['elapsed_ns'] / s['calls'] for s in batches if s['phase'] == 'hot']
    total_calls = BANKS * LEAVES_PER_BANK * LANES
    return {
        'clock_call_mean_ns': batches[0]['elapsed_ns'] / batches[0]['passes'],
        'first_sweep_ns_per_call': sum(cold_ns) / total_calls,
        'warm_sweep_ns_per_call': sum(warm_ns) / total_calls,
        'first_minus_warm_ns_per_call': (sum(cold_ns) - sum(warm_ns)) / total_calls,
        'hot_median_ns_per_call': median(hot_ns),
        'ticks_per_second': frequency,
        'verified_calls': sum(s['calls'] for s in batches),
        'batches': batches,
    }


RATIO_METRICS = ('first_sweep_ns_per_call', 'warm_sweep_ns_per_call', 'hot_median_ns_per_call')
METRICS = (*RATIO_METRICS, 'first_minus_warm_ns_per_call', 'clock_call_mean_ns')


def distribution(values):
    return {'minimum': min(values), 'median': median(values), 'maximum': max(values)}


def describe(runs):
    return {metric: distribution([run[metric] for run in runs]) for metric in METRICS}


def summarize(groups, cache_state):
    results = {}
    seen = set()
    frequency = None
    for label, *paths in groups:
        if not paths or label in results:
            raise ValueError('each group needs a distinct name and at least one capture')
        runs = []
        for path in paths:
            capture = Path(path).read_text(encoding='ascii')
            if capture in seen:
                raise ValueError(f'duplicate capture: {path}')
            seen.add(capture)
            result = read(capture)
            if frequency not in (None, result['ticks_per_second']):
                raise ValueError('group contrast needs matching timer frequencies')
            frequency = result['ticks_per_second']
            runs.append({'capture': str(path), **result})
        results[label] = {'processes': len(runs), 'distribution': describe(runs), 'verified': runs}
    base = next(iter(results))
    reference = results[base]['distribution']
    for label, group in results.items():
        if label != base:
            group['ratio_to_baseline'] = {metric: group['distribution'][metric]['median'] / reference[metric]['median']
                                          for metric in RATIO_METRICS}
    return {'baseline': base, 'cache_state_declared': cache_state, 'clock_frequency_hz': frequency, 'groups': results}


def summarize_blocks(blocks, cache_state):
    baseline = ['baseline']
    candidate = ['candidate']
    groups_by_arm = {'A': baseline, 'B': candidate}
    for order, *paths in blocks:
        if order not in ('ABBA', 'BAAB') or len(paths) != 4:
            raise ValueError('a block needs ABBA or BAAB order and four captures in execution order')
        for arm, path in zip(order, paths, strict=True):
            groups_by_arm[arm].append(path)

    report = summarize([baseline, candidate], cache_state)
    captures = {run['capture']: run for group in report['groups'].values() for run in group['verified']}
    contrasts = []
    for order, *paths in blocks:
        matched = {'A': [], 'B': []}
        for arm, path in zip(order, paths, strict=True):
            matched[arm].append(captures[str(path)])
        averages = {arm: {metric: mean(run[metric] for run in runs) for metric in RATIO_METRICS}
                    for arm, runs in matched.items()}
        contrasts.append({'order': order, 'captures': list(map(str, paths)),
                          'baseline_mean': averages['A'], 'candidate_mean': averages['B'],
                          'ratio_to_baseline': {metric: averages['B'][metric] / averages['A'][metric]
                                                for metric in RATIO_METRICS}})
    report['blocks'] = contrasts
    report['block_ratio_distribution'] = {metric: distribution([b['ratio_to_baseline'][metric] for b in contrasts])
                                          for metric in RATIO_METRICS}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--group', action='append', nargs='+', metavar='LABEL_OR_CAPTURE')
    mode.add_argument('--block', action='append', nargs=5, metavar=('ORDER', 'RUN1', 'RUN2', 'RUN3', 'RUN4'),
                      help='repeat for each ABBA or BAAB block, with A as baseline and paths in execution order')
    parser.add_argument('--cache-state', choices=('unspecified', 'persistent-disabled', 'same-retained-policy', 'native'),
                        default='unspecified', help='operator declaration, not inferred from CSV')
    args = parser.parse_args()
    try:
        report = (summarize_blocks(args.block, args.cache_state) if args.block
                  else summarize(args.group, args.cache_state))
    except (ValueError, OSError, csv.Error) as error:
        parser.exit(1, f'fex-jit-probe: {error}\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
