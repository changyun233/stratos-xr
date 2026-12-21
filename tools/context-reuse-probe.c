// Alternate two execution breakpoints on this thread. Exercise ordinary code
// between activations and invalidate a parked translation part way through.
#include <windows.h>

static CONTEXT regs;
static volatile LONG hits, calls, expected_calls;
static volatile DWORD64 armed;
static HANDLE report;

__attribute__((noinline)) static void first(void) { calls++; }
__attribute__((noinline)) static void second(void) { calls += 2; }

static LONG CALLBACK on_step(EXCEPTION_POINTERS *p) {
    CONTEXT *ctx = p->ContextRecord;
    if (p->ExceptionRecord->ExceptionCode != EXCEPTION_SINGLE_STEP ||
        !armed || ctx->Rip != armed) return EXCEPTION_CONTINUE_SEARCH;
    if (ctx->Dr0 != armed || !(ctx->Dr6 & 1) || !(ctx->Dr7 & 1)) ExitProcess(3);
    ++hits;
    armed = 0;
    ctx->Dr0 = ctx->Dr7 = 0;
    ctx->ContextFlags |= CONTEXT_DEBUG_REGISTERS;
    return EXCEPTION_CONTINUE_EXECUTION;
}

static void set_target(void (*target)(void)) {
    armed = (DWORD64)target;
    regs.ContextFlags = CONTEXT_DEBUG_REGISTERS;
    regs.Dr0 = armed;
    regs.Dr7 = 1;
    if (!SetThreadContext(GetCurrentThread(), &regs)) ExitProcess(4);
}

static void check(void (*target)(void), LONG weight, LONG count) {
    target();
    expected_calls += weight;
    if (hits != count || calls != expected_calls || armed) ExitProcess(5);
    regs.ContextFlags = CONTEXT_DEBUG_REGISTERS;
    if (!GetThreadContext(GetCurrentThread(), &regs) || (regs.Dr7 & 1)) ExitProcess(6);
    first();
    second();
    expected_calls += 3;
    if (calls != expected_calls || hits != count) ExitProcess(7);
}

void mainCRTStartup(void) {
    DWORD written;
    report = CreateFileA("C:\\stratos-xr\\reuse-probe.txt", GENERIC_WRITE, FILE_SHARE_READ,
                         NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (report == INVALID_HANDLE_VALUE) ExitProcess(1);
    if (!AddVectoredExceptionHandler(1, on_step)) ExitProcess(2);
    WriteFile(report, "start\n", 6, &written, NULL);
    DWORD start = GetTickCount();
    for (LONG i = 1; i <= 128; i++) {
        if (i == 35 && !FlushInstructionCache(GetCurrentProcess(), first, 1)) ExitProcess(8);
        if (i <= 64) {
            set_target(first);
            check(first, 1, i);
        } else {
            if (i == 96) set_target(first);
            set_target(second);
            check(second, 2, i);
        }
    }
    DWORD elapsed = GetTickCount() - start;
    char text[96];
    int length = wsprintfA(text, "result=pass hits=%ld calls=%ld elapsedMs=%lu\n", hits, calls, elapsed);
    WriteFile(report, text, length, &written, NULL);
    CloseHandle(report);
#ifdef STRATOS_VIEW_PROBE
    // The host checks the read-only FOZ range in this process after the test.
    Sleep(5000);
#endif
    ExitProcess(0);
}
