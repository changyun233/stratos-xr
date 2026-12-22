/* Time fixed, precompiled arithmetic functions without loading guest libraries. */
#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <stdio.h>
#include <time.h>
#endif

#include "banks.h"

enum { TIMER_READS = 128, ROWS = 1 + 2 * BANKS + HOT_BATCHES };

struct values { uint64_t sum, weighted; };
struct sample {
    const char *phase;
    unsigned index, passes, calls;
    uint64_t ticks;
    struct values observed;
};

static const jit_leaf *const tables[BANKS] = {bank_0, bank_1, bank_2, bank_3};

static bool timer_rate(uint64_t *hz)
{
#ifdef _WIN32
    LARGE_INTEGER frequency;
    if (!QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0)
        return false;
    *hz = (uint64_t)frequency.QuadPart;
#else
    *hz = UINT64_C(1000000000);
#endif
    return true;
}

static bool timer_read(uint64_t *value)
{
#ifdef _WIN32
    LARGE_INTEGER ticks;
    if (!QueryPerformanceCounter(&ticks) || ticks.QuadPart < 0)
        return false;
    *value = (uint64_t)ticks.QuadPart;
#else
    struct timespec stamp;
    if (clock_gettime(CLOCK_MONOTONIC, &stamp) || stamp.tv_sec < 0)
        return false;
    *value = (uint64_t)stamp.tv_sec * UINT64_C(1000000000) + (uint64_t)stamp.tv_nsec;
#endif
    return true;
}

static __attribute__((noinline)) struct values sweep(const jit_leaf *table, unsigned bank, unsigned count)
{
    struct values result = {0, 0};
    unsigned first = bank * LEAVES_PER_BANK;
    for (unsigned i = 0; i < count; i++)
    {
        unsigned index = first + i;
        jit_leaf fn = table[i];
        for (unsigned lane = 0; lane < LANES; lane++)
        {
            uint32_t input = UINT32_C(0x21658a11) + index * UINT32_C(10007) + lane * UINT32_C(700001);
            uint32_t answer = fn(input, lane);
            result.sum += answer;
            result.weighted += (uint64_t)answer * (index * LANES + lane + 1);
        }
    }
    return result;
}

static bool measure(struct sample *sample, unsigned bank, unsigned count)
{
    uint64_t start, end;
    if (!timer_read(&start))
        return false;
    for (unsigned pass = 0; pass < sample->passes; pass++)
        for (unsigned i = bank; i < bank + count; i++)
        {
            struct values part = sweep(tables[i], i, LEAVES_PER_BANK);
            sample->observed.sum += part.sum;
            sample->observed.weighted += part.weighted;
        }
    if (!timer_read(&end) || end < start)
        return false;
    sample->ticks = end - start;
    return true;
}

static bool emit(const char *buffer, size_t count)
{
#ifdef _WIN32
    DWORD wrote;
    return WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), buffer, (DWORD)count, &wrote, NULL) && wrote == count;
#else
    return fwrite(buffer, 1, count, stdout) == count;
#endif
}

static char *text(char *out, const char *text)
{
    while (*text)
        *out++ = *text++;
    return out;
}

static char *number(char *out, uint64_t value)
{
    char digits[20];
    size_t n = 0;
    do
    {
        digits[n++] = (char)('0' + value % 10);
        value /= 10;
    } while (value);
    while (n)
        *out++ = digits[--n];
    return out;
}

static bool row(const struct sample *sample, uint64_t hz)
{
    char buffer[256];
    char *out = text(buffer, sample->phase);
    const uint64_t fields[] = {
        sample->index, sample->passes, sample->calls, sample->ticks, hz,
        sample->observed.sum, sample->observed.weighted,
    };
    for (size_t i = 0; i < sizeof(fields) / sizeof(fields[0]); i++)
    {
        *out++ = ',';
        out = number(out, fields[i]);
    }
    *out++ = '\n';
    return emit(buffer, (size_t)(out - buffer));
}

static int run(void)
{
    static const char title[] = "# fex-jit-probe-v1\nphase,index,passes,calls,ticks,ticks_per_second,sum,weighted_sum\n";
    static const char finish[] = "# ok\n";
    struct sample samples[ROWS];
    struct values hot_ref = {0, 0};
    uint64_t hz, start, end;
    unsigned used = 0;

    if (!timer_rate(&hz) || !timer_read(&start))
        return 1;
    for (unsigned i = 0; i < TIMER_READS; i++)
        if (!timer_read(&end))
            return 1;
    if (end < start)
        return 1;
    samples[used++] = (struct sample){.phase = "clock", .passes = TIMER_READS, .ticks = end - start};

    for (unsigned bank = 0; bank < BANKS; bank++)
    {
        const char *phases[] = {"first", "warm"};
        struct values first = {0, 0};
        for (unsigned pass = 0; pass < 2; pass++)
        {
            struct sample sample = {.phase = phases[pass], .index = bank, .passes = 1, .calls = LEAVES_PER_BANK * LANES};
            if (!measure(&sample, bank, 1))
                return 1;
            if (pass == 0)
                first = sample.observed;
            else if (sample.observed.sum != first.sum || sample.observed.weighted != first.weighted)
                return 3;
            samples[used++] = sample;
        }
        hot_ref.sum += first.sum * HOT_PASSES;
        hot_ref.weighted += first.weighted * HOT_PASSES;
    }
    for (unsigned batch = 0; batch < HOT_BATCHES; batch++)
    {
        struct sample sample = {.phase = "hot", .index = batch, .passes = HOT_PASSES,
                                .calls = HOT_PASSES * BANKS * LEAVES_PER_BANK * LANES};
        if (!measure(&sample, 0, BANKS))
            return 1;
        if (sample.observed.sum != hot_ref.sum || sample.observed.weighted != hot_ref.weighted)
            return 3;
        samples[used++] = sample;
    }
    if (!emit(title, sizeof(title) - 1))
        return 2;
    for (unsigned i = 0; i < used; i++)
        if (!row(&samples[i], hz))
            return 2;
    return emit(finish, sizeof(finish) - 1) ? 0 : 2;
}

#ifdef _WIN32
void mainCRTStartup(void)
{
    ExitProcess((UINT)run());
}
#else
int main(void)
{
    int result = run();
    return fflush(stdout) ? 2 : result;
}
#endif
