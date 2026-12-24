// Compare single calls and packed descriptors. All paths write every result.
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "batch.h"
#ifdef _WIN32
#include "bench_common.h"
#else
typedef uint64_t (*leaf_fn)(const void *, uint64_t, uint64_t);
extern uint64_t lifted_leaf(const void *, uint64_t, uint64_t);
#endif

enum { count = 4093, variants = 6, max_batch = 64 };
#ifdef ORIGINAL_ENTRY
extern uint64_t __attribute__((ms_abi)) ORIGINAL_ENTRY(const void *, uint64_t, uint64_t);
static uint64_t original(const void *data, uint64_t length, uint64_t seed)
{
    return ORIGINAL_ENTRY(data, length, seed);
}
#endif

static uint64_t pool[8192], results[count], reference[count];
#ifdef PACK_BATCH_INPUTS
/* The upstream producer supplies offset and length in separate arrays. */
static uint32_t offsets[count], lengths[count];
#else
static struct job jobs[count];
#endif
static const unsigned sizes[variants] = {0, 0, 1, 4, 16, max_batch};
static leaf_fn single[2];
static batch_fn batch;

static uint64_t next(uint64_t *s)
{
    *s ^= *s << 13;
    *s ^= *s >> 7;
    *s ^= *s << 17;
    return *s;
}

static void execute(unsigned mode, uint64_t seed)
{
    if (mode < 2) {
        leaf_fn fn = single[mode];
        for (unsigned i = 0; i < count; ++i) {
#ifdef PACK_BATCH_INPUTS
            seed = fn(pool + offsets[i], lengths[i], seed);
#else
            seed = fn(pool + jobs[i].offset_words, jobs[i].length, seed);
#endif
            results[i] = seed;
        }
    } else {
#ifdef PACK_BATCH_INPUTS
        struct job packed[max_batch];
#endif
        for (unsigned i = 0; i < count; i += sizes[mode]) {
            unsigned n = sizes[mode] < count - i ? sizes[mode] : count - i;
#ifdef PACK_BATCH_INPUTS
            for (unsigned j = 0; j < n; ++j)
                packed[j] = (struct job){offsets[i + j], lengths[i + j]};
            batch(pool, packed, n, seed, results + i);
#else
            batch(pool, jobs + i, n, seed, results + i);
#endif
            seed = results[i + n - 1];
        }
    }
}

int main(int argc, char **argv)
{
#ifdef _WIN32
    if (argc != 4 || strlen(argv[3]) != 1 || argv[3][0] < '1' || argv[3][0] > '3') return 2;
    unsigned trial = argv[3][0] - '1';
    single[0] = load_leaf(argv[1]);
    single[1] = load_leaf(argv[2]);
    HMODULE module = LoadLibraryA(argv[2]);
    FARPROC symbol = module ? GetProcAddress(module, "aot_batch") : NULL;
    LARGE_INTEGER frequency;
    if (!single[0] || !single[1] || !symbol || !QueryPerformanceFrequency(&frequency)
        || frequency.QuadPart <= 0) return 2;
    memcpy(&batch, &symbol, sizeof(batch));
    (void)ascending;
#ifdef PACK_BATCH_INPUTS
    puts("batch_input=pack_in_timed_region");
#endif
#else
    (void)argc;
    (void)argv;
    unsigned trial = 0;
    single[0] = single[1] = lifted_leaf;
#ifdef ORIGINAL_ENTRY
    single[0] = original;
#endif
    batch = aot_batch;
#endif
    uint64_t state = UINT64_C(0xf3de481d07) + trial;
    for (unsigned i = 0; i < 8192; ++i) pool[i] = next(&state);
    const unsigned mixes[] = {95, 75, 50, 10};
    for (unsigned j = 0; j < 4; ++j) {
        unsigned mix = mixes[(j + trial) % 4];
        for (unsigned i = 0; i < count; ++i) {
            uint32_t length = next(&state) % 100 < mix ? 1 + next(&state) % 64 : 257 + next(&state) % 768;
            uint32_t offset = next(&state) % 7168;
#ifdef PACK_BATCH_INPUTS
            offsets[i] = offset;
            lengths[i] = length;
#else
            jobs[i] = (struct job){offset, length};
#endif
        }
        uint64_t seed = UINT64_MAX;
        execute(0, seed);
        memcpy(reference, results, sizeof(results));
#ifndef _WIN32
        if (fwrite(reference, sizeof(reference), 1, stdout) != 1) return 2;
#endif
        for (unsigned round = 0; round <= 6; ++round) {
            for (unsigned k = 0; k < variants; ++k) {
                unsigned m = (k + round + trial) % variants;
                for (unsigned i = 0; i < count; ++i) results[i] = ~reference[i];
#ifdef _WIN32
                LARGE_INTEGER a, b;
                if (!QueryPerformanceCounter(&a)) return 2;
#endif
                execute(m, seed);
#ifdef _WIN32
                if (!QueryPerformanceCounter(&b) || b.QuadPart <= a.QuadPart) return 2;
                if (round) printf("mix=%u round=%u mode=%u batch=%u ns=%.2f\n", mix, round, m,
                    sizes[m], (b.QuadPart - a.QuadPart) * 1e9 / frequency.QuadPart / count);
#endif
                if (memcmp(reference, results, sizeof(results))) return 1;
            }
        }
    }
    return 0;
}
