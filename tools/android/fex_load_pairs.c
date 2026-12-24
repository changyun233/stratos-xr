// AArch64 codegen experiment for two independent, adjacent, ordinary loads.
// No guest data. Neither pair loads nor indexed loads replace acquire loads.
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

typedef struct { uint64_t a, b; } Pair;
static Pair pairs[1 << 19] __attribute__((aligned(64)));
static uint64_t table[8192] __attribute__((aligned(64)));

#define TWO "ldr x9, [%[p]]\n ldr x10, [%[p], #8]\n"
#define PAIR "ldp x9, x10, [%[p]]\n"
#define SPLIT "add x11, %[t], x9, lsl #3\n ldr x11, [x11]\n"
#define INDEX "ldr x11, [%[t], x9, lsl #3]\n"
#define RUN(NAME, LOAD, LOOKUP) \
static __attribute__((noinline)) uint64_t NAME(size_t n) { \
    const Pair *p = pairs; \
    uint64_t sum = 0; \
    __asm__ volatile ("1:\n" LOAD LOOKUP \
        "add x11, x11, x10\n add %[s], %[s], x11\n" \
        "add %[p], %[p], #16\n subs %[n], %[n], #1\n b.ne 1b\n" \
        : [s] "+&r"(sum), [p] "+&r"(p), [n] "+&r"(n) \
        : [t] "r"(table) : "x9", "x10", "x11", "memory", "cc"); \
    return sum; \
}
RUN(scalar, TWO, SPLIT)
RUN(pair, PAIR, SPLIT)
RUN(indexed, TWO, INDEX)
RUN(both, PAIR, INDEX)

static int64_t now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)) abort();
    return t.tv_sec * INT64_C(1000000000) + t.tv_nsec;
}

int main(void) {
    uint64_t (*const run[])(size_t) = {scalar, pair, indexed, both};
    const char *name[] = {"scalar", "pair", "indexed", "both"};
    uint64_t state = 17;
    for (size_t i = 0; i < 8192; i++) table[i] = i * i + 31;
    for (size_t i = 0; i < (1 << 19); i++) {
        state = state * UINT64_C(6364136223846793005) + 1;
        pairs[i] = (Pair){state >> 51, state};
    }
    // 32 KiB and 8 MiB sequential inputs, same 64 KiB indexed table.
    for (size_t n = 2048; n <= (1 << 19); n *= 256) {
        uint64_t expected = 0;
        for (size_t i = 0; i < n; i++) expected += table[pairs[i].a] + pairs[i].b;
        for (unsigned round = 0; round < 20; round++) {
            for (unsigned j = 0; j < 4; j++) {
                unsigned k = (round + j) % 4;
                int64_t begin = now();
                for (size_t i = 0; i < (1 << 21) / n; i++)
                    if (run[k](n) != expected) return 1;
                int64_t elapsed = now() - begin;
                if (round >= 4)
                    printf("%zu %s %.5f\n", n, name[k], elapsed / (double)(1 << 21));
            }
        }
    }
    return 0;
}
