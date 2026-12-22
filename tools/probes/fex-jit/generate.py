"""Generate static C translation units. The executable never generates code."""
import argparse
from pathlib import Path
from fex_jit_spec import BANKS, LEAVES_PER_BANK, LANES, HOT_BATCHES, HOT_PASSES, operands


def leaf(index, lanes):
    pieces = [f'static __attribute__((noinline)) uint32_t leaf_{index}(uint32_t x, unsigned lane)',
              '{', '    switch (lane & 7u)', '    {']
    for lane, (add, div, shift, bit, sub, mul, shr, div2, mul2) in enumerate(lanes):
        case = f'case {lane}' if lane < 7 else 'default'
        pieces += [f'        {case}:', '        {', f'            uint32_t a = x + {add}u;',
                   f'            uint32_t q = a / {div}u;', f'            uint32_t b = q + (a << {shift});',
                   f'            if (a & (1u << {bit}))', f'                b += (a >> {shr}) - {sub}u;',
                   '            else', f'                b ^= (a - q * {div}u) * {mul}u;',
                   f'            a = b ^ (a >> {shr});', f'            return a + (a / {div2}u) * {mul2}u;', '        }']
    return '\n'.join([*pieces, '    }', '}'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    params = tuple(operands())
    header = ['#ifndef JIT_PROBE_BANKS_H', '#define JIT_PROBE_BANKS_H', '#include <stdint.h>', '',
              'typedef uint32_t (*jit_leaf)(uint32_t x, unsigned lane);',
              f'enum {{ BANKS = {BANKS}, LEAVES_PER_BANK = {LEAVES_PER_BANK}, LANES = {LANES},',
              f'       HOT_BATCHES = {HOT_BATCHES}, HOT_PASSES = {HOT_PASSES} }};']
    header += [f'extern const jit_leaf bank_{bank}[LEAVES_PER_BANK];' for bank in range(BANKS)]
    (output / 'banks.h').write_text('\n'.join([*header, '#endif', '']), encoding='ascii')
    for bank in range(BANKS):
        start = bank * LEAVES_PER_BANK
        end = start + LEAVES_PER_BANK
        entries = [f'    leaf_{i},' for i in range(start, end)]
        body = ['#include "banks.h"', *(leaf(i, params[i]) for i in range(start, end)),
                f'const jit_leaf bank_{bank}[LEAVES_PER_BANK] = {{', *entries, '};', '']
        (output / f'bank-{bank}.c').write_text('\n\n'.join(body), encoding='ascii')


if __name__ == '__main__':
    main()
