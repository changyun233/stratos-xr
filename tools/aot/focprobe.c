// Self-contained x64 guest. Compare JIT and both cache paths without any game
// code or input files. The volatile pointer also gives the PE a relocation.
#include <stdint.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <stdio.h>
#endif

#ifndef PROBE_VARIANT
#define PROBE_VARIANT 0
#endif
static const uint64_t initial = UINT64_C(0xd1b54a32d192ed03);
static const uint64_t *volatile start = &initial;
static volatile uint32_t variant = PROBE_VARIANT;

#if defined(PROBE_WIDE) || defined(PROBE_LARGE) || defined(PROBE_PARTIAL)
// Keep each indirect target separate and traverse more than one 4 KiB page.
// The build script expands this same list for the host oracle and both PEs.
#ifdef PROBE_LARGE
#define NAME "FOCLARGE "
#define EXPECTED UINT64_C(0xe273cbb185a828c1)
#define STEP_COUNT 4096
#else
#define NAME "FOCWIDE "
#define EXPECTED UINT64_C(0xfdb9a64370ceffdf)
#define STEP_COUNT 256
#endif
#define STEP(N) static __attribute__((noinline, aligned(128))) uint64_t step_##N(uint64_t v) { \
    for (uint32_t i = 0; i < 16; ++i) { \
        v += (uint64_t)((N + 1u) * 0x9e3779b9u) + i; \
        v ^= v << (3 + N % 11); \
        v ^= v >> (7 + N % 19); \
        v *= UINT64_C(0x100000001b3); \
    } \
    return v; \
}
#include "steps.inc"
#undef STEP
#define STEP(N) step_##N,
static uint64_t (*volatile steps[])(uint64_t) = {
#include "steps.inc"
};
#undef STEP
_Static_assert(sizeof(steps) / sizeof(*steps) == STEP_COUNT, "incomplete step table");

#ifdef PROBE_PARTIAL
#define HALF_EXPECTED UINT64_C(0x9ce169e614194662)
static __attribute__((noinline)) uint64_t work(uint64_t v, unsigned count)
#else
static __attribute__((noinline)) uint64_t work(uint64_t v)
#endif
{
#ifndef PROBE_PARTIAL
    const unsigned count = STEP_COUNT;
#endif
    for (unsigned i = 0; i < count; ++i)
        v = steps[i](v);
    return v;
}
#else
#define NAME "FOCPROBE "
#define EXPECTED UINT64_C(0x3724d3134dad75ff)
static __attribute__((noinline)) uint64_t work(uint64_t v)
{
    for (uint32_t i = 0; i < 8192; ++i) {
        v ^= v << 7;
        v ^= v >> 9;
        v = (v + (i ^ 0x9e3779b9u)) * 16777619u;
    }
    return v;
}
#endif

#ifdef _WIN32
static void hex(char *dst, uint64_t value)
{
    for (int i = 15; i >= 0; --i) {
        dst[i] = "0123456789abcdef"[value & 15];
        value >>= 4;
    }
}

void entry(void)
{
    static char out[] = NAME "base=0000000000000000 result=0000000000000000 variant=0\n";
#ifdef PROBE_PARTIAL
    char half[2];
    unsigned count = GetEnvironmentVariableA("STRATOS_FOC_HALF", half, sizeof(half)) == 1
        ? 128u : STEP_COUNT;
    uint64_t v = work(*start, count);
    uint64_t expected = count == STEP_COUNT ? EXPECTED : HALF_EXPECTED;
#else
    uint64_t v = work(*start);
    const uint64_t expected = EXPECTED;
#endif
    hex(out + sizeof(NAME "base=") - 1, (uintptr_t)GetModuleHandleA(NULL));
    hex(out + sizeof(NAME "base=0000000000000000 result=") - 1, v);
    out[sizeof(out) - 3] = '0' + variant;
    DWORD written;
    if (!WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), out, sizeof(out) - 1, &written, NULL)
        || written != sizeof(out) - 1)
        ExitProcess(2);
#if defined(PROBE_WIDE) || defined(PROBE_LARGE)
    // Only the untimed DiskCache priming process gets a positive delay.
    // Exercise exactly the same guest call sites in every mode.
    char prime[2];
    Sleep(500u * GetEnvironmentVariableA("STRATOS_FOC_PRIME", prime, sizeof(prime)));
#endif
    ExitProcess(v == expected ? 0 : 1);
}
#else
int main(void)
{
#ifdef PROBE_PARTIAL
    printf("%016llx\n", (unsigned long long)work(*start, 128));
    unsigned count = STEP_COUNT;
    uint64_t v = work(*start, count);
#else
    uint64_t v = work(*start);
#endif
    printf("%016llx\n", (unsigned long long)v);
    return v != EXPECTED || variant;
}
#endif
