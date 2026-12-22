"""Fixed compile-time operand stream shared by C code generation and the oracle."""
BANKS = 4
LEAVES_PER_BANK = 256
LANES = 8
HOT_BATCHES = 5
HOT_PASSES = 8
MASK = (1 << 32) - 1


def operands():
    state = 510517

    def bounded(low, high):
        nonlocal state
        state = (1664525 * state + 1013904223) & MASK
        return low + (state >> 8) % (high - low + 1)

    for _ in range(BANKS * LEAVES_PER_BANK):
        yield tuple((bounded(50000, 7000000), bounded(3, 197), bounded(1, 9),
                     bounded(1, 29), bounded(20000, 12000000), bounded(3, 99),
                     bounded(2, 19), bounded(7, 253), bounded(11, 73)) for _ in range(LANES))
