// Exercise the sweep-derived rule on a different mix of calls and input data.
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include "bench_common.h"

enum { calls = 4096, repeats = 8, rounds = 9, policies = 3 };
static uint64_t data[8192];
static struct request { const uint64_t *p; unsigned length; } work[calls];

static uint64_t random_word(uint64_t *state)
{
    *state ^= *state << 13;
    *state ^= *state >> 7;
    *state ^= *state << 17;
    return *state;
}

static unsigned prepare(uint64_t *state, unsigned percent_short)
{
    unsigned small = 0;
    for (unsigned i = 0; i < calls; ++i) {
        int short_call = random_word(state) % 100 < percent_short;
        unsigned length = short_call ? 1 + random_word(state) % 64 : 257 + random_word(state) % 768;
        // Always advance the generator so the control sees identical lengths.
        unsigned offset = random_word(state) % 7168;
#ifdef FIXED_START
        offset = 0;
#endif
        work[i] = (struct request){data + offset, length};
        small += length < THRESHOLD;
    }
    return small;
}

// The fixed variants take one target outside the loop. The hybrid pays for its
// own per-call decision. Feed each output into the next seed in all three.
#define CALLS(target) do { \
    for (unsigned rep = 0; rep < repeats; ++rep) \
        for (unsigned i = 0; i < calls; ++i) { \
            unsigned length = work[i].length; \
            value = (target)(work[i].p, length, value); \
            digest += value; \
        } \
} while (0)

static int measure(leaf_fn *fn, int policy, double freq, double *ns, uint64_t *sum)
{
    LARGE_INTEGER start, end;
    uint64_t value = 13, digest = 0;
    if (!QueryPerformanceCounter(&start)) return 0;
    if (policy == 2) {
        CALLS(fn[length >= THRESHOLD]);
    } else {
        leaf_fn fixed = fn[policy];
        CALLS(fixed);
    }
    if (!QueryPerformanceCounter(&end) || end.QuadPart <= start.QuadPart) return 0;
    *ns = (end.QuadPart - start.QuadPart) * 1e9 / (freq * repeats * calls);
    *sum = digest;
    return 1;
}

int main(int argc, char **argv)
{
    if (argc != 4 || strlen(argv[3]) != 1 || argv[3][0] < '1' || argv[3][0] > '3') return 2;
    unsigned trial = argv[3][0] - '1';
    leaf_fn fn[] = {load_leaf(argv[1]), load_leaf(argv[2])};
    LARGE_INTEGER frequency;
    if (!fn[0] || !fn[1] || !QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0) return 2;
    uint64_t state = UINT64_C(0xf3de481d07) + trial;
    for (unsigned i = 0; i < 8192; ++i) data[i] = random_word(&state);
#ifdef NO_UPPERCASE
    // Force every byte above ASCII while keeping the same memory access pattern.
    for (unsigned i = 0; i < 8192; ++i) data[i] |= UINT64_C(0x8080808080808080);
#endif
    const unsigned mixes[] = {95, 75, 50, 10};
    for (unsigned j = 0; j < 4; ++j) {
        unsigned mix = mixes[(j + trial) % 4];
        unsigned small = prepare(&state, mix);
        for (int i = 0; i < calls; ++i)
            if (fn[0](work[i].p, work[i].length, i) != fn[1](work[i].p, work[i].length, i))
                return 1;
        double times[policies][rounds];
        for (int r = -1; r < rounds; ++r) {
            uint64_t checks[policies];
            for (unsigned k = 0; k < policies; ++k) {
                unsigned m = (k + trial + r + 1) % policies;
                double warm;
                if (!measure(fn, m, frequency.QuadPart, r < 0 ? &warm : &times[m][r], &checks[m]))
                    return 2;
            }
            if (checks[0] != checks[1] || checks[0] != checks[2]) return 1;
            if (r >= 0)
                printf("mix=%u round=%d x64_ns=%.2f arm64ec_ns=%.2f hybrid_ns=%.2f checksum=%016" PRIx64 "\n",
                       mix, r + 1, times[0][r], times[1][r], times[2][r], checks[0]);
        }
        for (int m = 0; m < policies; ++m)
            qsort(times[m], rounds, sizeof(double), ascending);
        printf("mix=%u short_calls=%u threshold=%d median_x64_ns=%.2f median_arm64ec_ns=%.2f median_hybrid_ns=%.2f\n",
               mix, small, THRESHOLD, times[0][4], times[1][4], times[2][4]);
    }
    return 0;
}
