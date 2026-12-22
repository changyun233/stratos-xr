/* Single-thread, no-CRT test for the Wine ARM64EC current-thread context bridge. */
#include <windows.h>

enum { ROUNDS = 8, PHASES = 13 };
enum { OFF, A, B, C, INNER, WRITE };
static const BYTE slots[PHASES][2] = {
    {OFF, OFF}, {A, OFF}, {B, OFF}, {B, B}, {OFF, B}, {OFF, C},
    {C, INNER}, {OFF, INNER}, {INNER, OFF}, {B, A},
    {WRITE, OFF}, {A, OFF}, {OFF, OFF}
};
extern DWORD leaf_a(DWORD), leaf_b(DWORD), leaf_c(DWORD), cross_leaf(DWORD), write_leaf(DWORD);
extern const BYTE inside_cross[], after_write[];
volatile DWORD test_cell;

struct result {
    DWORD magic, version, status, round, phase, leaf, configs, flushes, calls, hits, sum;
    DWORD masks[4], phase_hits[PHASES];
};
static volatile struct result out = {.magic = 0x31505845, .version = 2};
static CONTEXT set, got;
static HANDLE file;
static volatile DWORD expected_mask, expected_input;
static volatile DWORD64 expected_pc;

static __attribute__((noreturn)) void finish(DWORD code)
{
    DWORD written = 0;
    out.status = code;
    if (!WriteFile(file, (const void *)&out, sizeof(out), &written, NULL) ||
        written != sizeof(out) || !FlushFileBuffers(file))
        code = 99;
    CloseHandle(file);
    ExitProcess(code);
}

static DWORD64 target(BYTE which)
{
    switch (which) {
    case A: return (DWORD64)leaf_a;
    case B: return (DWORD64)leaf_b;
    case C: return (DWORD64)leaf_c;
    case INNER: return (DWORD64)inside_cross;
    case WRITE: return (DWORD64)&test_cell;
    default: return 0;
    }
}

static BOOL registers_match(const CONTEXT *ctx, DWORD mask)
{
    return (ctx->ContextFlags & CONTEXT_DEBUG_REGISTERS) == CONTEXT_DEBUG_REGISTERS &&
        ctx->Dr0 == set.Dr0 && ctx->Dr1 == set.Dr1 && !ctx->Dr2 && !ctx->Dr3 &&
        (ctx->Dr6 & 0xe00f) == mask && ctx->Dr7 == (set.Dr7 ? set.Dr7 | 0x400 : 0);
}

static LONG CALLBACK on_step(EXCEPTION_POINTERS *ep)
{
    CONTEXT *ctx = ep->ContextRecord;
    DWORD mask = expected_mask;
    if (ep->ExceptionRecord->ExceptionCode != EXCEPTION_SINGLE_STEP)
        return EXCEPTION_CONTINUE_SEARCH;
    if (!mask || mask > 3 || ctx->Rip != expected_pc ||
        (DWORD64)ep->ExceptionRecord->ExceptionAddress != expected_pc)
        finish(20);
    if (!registers_match(ctx, mask)) finish(21);
    if (out.leaf == WRITE) {
        if (test_cell != expected_input) finish(22);
    } else {
        /* The only execution targets are our four single-byte NOPs.
           Keep all slots active and resume at the first real operation. */
        if (out.leaf < A || out.leaf > INNER || ctx->Rip != target((BYTE)out.leaf) ||
            *(const volatile BYTE *)ctx->Rip != 0x90) finish(23);
        ++ctx->Rip;
    }
    expected_mask = 0;
    ++out.hits;
    ++out.masks[mask];
    ++out.phase_hits[out.phase];
    return EXCEPTION_CONTINUE_EXECUTION;
}

static void check_context(void)
{
    got.ContextFlags = CONTEXT_DEBUG_REGISTERS;
    if (!GetThreadContext(GetCurrentThread(), &got)) finish(10);
    if (!registers_match(&got, 0)) finish(11);
}

static void configure(BYTE first, BYTE second)
{
    set.ContextFlags = CONTEXT_DEBUG_REGISTERS;
    set.Dr0 = target(first);
    set.Dr1 = target(second);
    set.Dr7 = (first ? 1u : 0u) | (second ? 4u : 0u);
    if (first == WRITE) set.Dr7 |= 13u << 16; /* four-byte write to our own DWORD */
    if (!SetThreadContext(GetCurrentThread(), &set)) finish(12);
    check_context();
    ++out.configs;
}

/* Reuse the same direct call sites before and after every context update. */
static __attribute__((noinline)) void run_leaf(BYTE leaf, BYTE first, BYTE second)
{
    static const DWORD add[] = {0, 3, 7, 11, 270, 19};
    DWORD x = out.calls + 1, y;
    DWORD hits = out.hits;
    DWORD mask = (first == leaf ? 1u : 0u) | (second == leaf ? 2u : 0u);
    out.leaf = leaf;
    expected_input = x;
    expected_pc = leaf == WRITE ? (DWORD64)after_write : target(leaf);
    expected_mask = mask;
    switch (leaf) {
    case A: y = leaf_a(x); break;
    case B: y = leaf_b(x); break;
    case C: y = leaf_c(x); break;
    case INNER: y = cross_leaf(x); break;
    case WRITE: y = write_leaf(x); break;
    default: finish(30);
    }
    ++out.calls;
    if (expected_mask || out.hits != hits + !!mask) finish(31);
    if (y != x + add[leaf] || (leaf == WRITE && test_cell != x)) finish(32);
    out.sum += y;
}

void mainCRTStartup(void)
{
    file = CreateFileA("C:\\stratos-xr\\exec-pages-test.bin", GENERIC_WRITE, 0,
                       NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) ExitProcess(1);
    if ((target(A) >> 12) != (target(B) >> 12) || target(A) == target(B) ||
        (target(A) >> 12) == (target(C) >> 12) ||
        ((DWORD64)cross_leaf & 4095) != 4093 || target(INNER) != (DWORD64)cross_leaf + 6 ||
        (target(WRITE) & 3)) finish(2);
    for (BYTE id = A; id <= INNER; ++id)
        if (*(const volatile BYTE *)target(id) != 0x90) finish(2);
    PVOID veh = AddVectoredExceptionHandler(1, on_step);
    if (!veh) finish(3);
    for (DWORD r = 0; r < ROUNDS; ++r) {
        out.round = r;
        for (DWORD p = 0; p < PHASES; ++p) {
            out.phase = p;
            BYTE first = slots[p][0], second = slots[p][1];
            configure(first, second);
            for (DWORD pass = 0; pass < 2; ++pass) {
                if (pass && (p == 3 || p == 7 || p == 12)) {
                    const void *start = p == 7 ? (const void *)cross_leaf : (const void *)leaf_b;
                    if (!FlushInstructionCache(GetCurrentProcess(), start, p == 7 ? 7 : 1)) finish(13);
                    ++out.flushes;
                }
                for (BYTE id = A; id <= WRITE; ++id) run_leaf(id, first, second);
                check_context();
            }
        }
    }
    if (!RemoveVectoredExceptionHandler(veh)) finish(14);
    finish(0);
}
