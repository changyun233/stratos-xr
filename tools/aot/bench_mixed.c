#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

enum { rounds = 8, max_length = 4096 };
static const unsigned lengths[] = {
    0, 1, 4, 8, 16, 24, 32, 48, 64, 80, 96, 112, 128, 160, 192, 256,
    384, 512, 768, 1024, 2048, max_length
};
enum { cases = sizeof(lengths) / sizeof(*lengths) };

#include "bench_common.h"

static int run(leaf_fn leaf, const uint64_t *data, uint64_t length, unsigned iterations,
               double frequency, double *ns, uint64_t *checksum)
{
    LARGE_INTEGER start, end;
    uint64_t sum = 0;
    if (!QueryPerformanceCounter(&start))
        return 0;
    for (unsigned i = 0; i < iterations; ++i)
        sum += leaf(data, length, i);
    if (!QueryPerformanceCounter(&end) || end.QuadPart <= start.QuadPart)
        return 0;
    *checksum = sum;
    *ns = (end.QuadPart - start.QuadPart) * 1e9 / (frequency * iterations);
    return 1;
}

int main(int argc, char **argv)
{
    if ((argc != 3 && argc != 4) ||
        (argc == 4 && (strlen(argv[3]) != 1 || argv[3][0] < '1' || argv[3][0] > '3'))) {
        fputs("Pass full Windows paths for the x64 DLL and the ARM64EC DLL, optionally trial 1 to 3\n", stderr);
        return 2;
    }
    leaf_fn leaf[] = {load_leaf(argv[1]), load_leaf(argv[2])};
    LARGE_INTEGER frequency;
    if (!leaf[0] || !leaf[1] || !QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0) {
        fputs("Could not load the two aot_leaf exports or initialize QPC\n", stderr);
        return 2;
    }
    unsigned trial = argc == 4 ? (unsigned)(argv[3][0] - '1') : 0;
    static uint64_t data[max_length];
    for (unsigned i = 0; i < max_length; ++i)
        data[i] = UINT64_C(0x9e3779b97f4a7c15) * (i + 1);
    for (unsigned test = 0; test < cases; ++test) {
        // Cycle through ascending, descending and interleaved sizes.
        unsigned slot = trial == 0 ? test : trial == 1 ? cases - 1 - test : (test * 7 + 3) % cases;
        unsigned length = lengths[slot];
        unsigned count = length <= 16 ? 131072u : 2097152u / length;
        const uint64_t seeds[] = {0, 1, UINT64_MAX, UINT64_C(0x8f31c94d5154ff01)};
        for (size_t k = 0; k < sizeof(seeds) / sizeof(*seeds); ++k) {
            if (leaf[0](data, length, seeds[k]) != leaf[1](data, length, seeds[k])) {
                fprintf(stderr, "Mismatch at length %u seed index %zu\n", length, k);
                return 1;
            }
        }
        double elapsed[2][rounds];
        uint64_t sum[2];
        for (int round = -1; round < rounds; ++round) {
            for (unsigned pass = 0; pass < 2; ++pass) {
                unsigned mode = pass ^ ((trial + test + (unsigned)(round + 1)) & 1u);
                double warmup;
                double *ns = round < 0 ? &warmup : &elapsed[mode][round];
                if (!run(leaf[mode], data, length, count, (double)frequency.QuadPart, ns, &sum[mode]))
                    return 2;
            }
            if (sum[0] != sum[1]) {
                fputs("Checksum mismatch\n", stderr);
                return 1;
            }
            if (round >= 0)
                printf("length=%u round=%d x64_ns=%.2f arm64ec_ns=%.2f checksum=%016" PRIx64 "\n",
                       length, round + 1, elapsed[0][round], elapsed[1][round], sum[0]);
        }
        qsort(elapsed[0], rounds, sizeof(double), ascending);
        qsort(elapsed[1], rounds, sizeof(double), ascending);
        double x64 = (elapsed[0][rounds / 2 - 1] + elapsed[0][rounds / 2]) / 2;
        double ec = (elapsed[1][rounds / 2 - 1] + elapsed[1][rounds / 2]) / 2;
        printf("length=%u median_x64_ns=%.2f median_arm64ec_ns=%.2f delta_ns=%.2f\n",
               length, x64, ec, ec - x64);
    }
    return 0;
}
