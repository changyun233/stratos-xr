// Synthetic AArch64 load throughput. No game code, hooks or system settings.
#define _GNU_SOURCE
#include <inttypes.h>
#include <sched.h>
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { ROUNDS = 9, ITERATIONS = 32768, OPS = 16 };
static _Alignas(128) unsigned char data[512];
static sigjmp_buf recover;

static void fault(int sig)
{
    siglongjmp(recover, sig);
}

// Same four cache-hot addresses and instruction count for every variant.
// Only these explicit assembly operations use potentially unaligned data.
#define LOADS(op) op " %0, [%5]\n" op " %1, [%6]\n" op " %2, [%7]\n" op " %3, [%8]\n"
#define BENCH(op) \
static __attribute__((noinline)) uint64_t op(const unsigned char *p, int n) { \
    uint64_t a, b, c, d; \
    __asm__ volatile(".arch armv8.4-a\n1:\n" \
        LOADS(#op) LOADS(#op) LOADS(#op) LOADS(#op) \
        "subs %w4, %w4, #1\n" "b.ne 1b\n" \
        : "=&r"(a), "=&r"(b), "=&r"(c), "=&r"(d), "+&r"(n) \
        : "r"(p), "r"(p+128), "r"(p+256), "r"(p+384) : "cc", "memory"); \
    return a + b + c + d; \
}

BENCH(ldr)
BENCH(ldar)
BENCH(ldapr)
BENCH(ldapur)

typedef uint64_t (*load_fn)(const unsigned char *, int);
static const struct { const char *name; load_fn run; } variants[] = {
    {"ldr", ldr}, {"ldar", ldar}, {"ldapr", ldapr}, {"ldapur", ldapur}
};
static const int offsets[] = {0, 1, 12, 60};
enum { N = sizeof(variants) / sizeof(variants[0]), M = sizeof(offsets) / sizeof(offsets[0]) };

static int probe(load_fn run, const unsigned char *p)
{
    int sig = sigsetjmp(recover, 1);
    if (sig)
        return sig;
    uint64_t expected = 0;
    for (int i = 0; i < 4; ++i) {
        uint64_t v;
        memcpy(&v, p + i * 128, sizeof(v));
        expected += v;
    }
    if (run(p, 32) != expected)
        exit(2);
    return 0;
}

static uint64_t now(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts))
        exit(2);
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

static int compare(const void *a, const void *b)
{
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return (x > y) - (x < y);
}

int main(void)
{
    for (unsigned i = 0; i < sizeof(data); ++i)
        data[i] = (unsigned char)(i * 37 + 29);
    int faults[N][M];
    struct sigaction action = {.sa_handler = fault}, bus, ill;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGBUS, &action, &bus) || sigaction(SIGILL, &action, &ill))
        return 2;
    for (int i = 0; i < N; ++i)
        for (int j = 0; j < M; ++j)
            faults[i][j] = probe(variants[i].run, data + offsets[j]);
    if (sigaction(SIGBUS, &bus, NULL) || sigaction(SIGILL, &ill, NULL) || faults[0][0])
        return 2;
    int cpu = sched_getcpu();
    uint64_t samples[N][M][ROUNDS];
    for (int round = -1; round < ROUNDS; ++round) {
        for (int k = 0; k < N * M; ++k) {
            int slot = (k + (round + 1) * 5) % (N * M);
            int i = slot / M, j = slot % M;
            if (faults[i][j])
                continue;
            uint64_t begin = now();
            variants[i].run(data + offsets[j], ITERATIONS);
            uint64_t elapsed = now() - begin;
            if (sched_getcpu() != cpu)
                return 3;
            if (round >= 0)
                samples[i][j][round] = elapsed;
        }
    }
    puts("cpu,op,offset,status,median_ns_per_load");
    for (int i = 0; i < N; ++i)
        for (int j = 0; j < M; ++j) {
            printf("%d,%s,%d,", cpu, variants[i].name, offsets[j]);
            if (faults[i][j]) {
                puts(faults[i][j] == SIGBUS ? "SIGBUS," : "SIGILL,");
                continue;
            }
            qsort(samples[i][j], ROUNDS, sizeof(uint64_t), compare);
            printf("ok,%.4f\n", samples[i][j][ROUNDS / 2] / (double)(ITERATIONS * OPS));
        }
    return 0;
}
