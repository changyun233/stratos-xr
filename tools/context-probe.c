// Exercise this thread's Win32 context round trip and exception return under ARM64EC.
#include <windows.h>

static volatile LONG hits, calls, delivered;
static CONTEXT context;
static HANDLE report;

static void log_line(const char *line) {
    DWORD written;
    WriteFile(report, line, lstrlenA(line), &written, NULL);
    FlushFileBuffers(report);
}

__attribute__((noinline)) static void sample(void) {
    calls++;
}

static LONG CALLBACK handle_step(EXCEPTION_POINTERS *p) {
    CONTEXT *ctx = p->ContextRecord;
    if (p->ExceptionRecord->ExceptionCode != EXCEPTION_SINGLE_STEP ||
        ctx->Rip != (DWORD64)sample) return EXCEPTION_CONTINUE_SEARCH;
    if (++hits > 1) ExitProcess(4);
    delivered = ctx->Dr0 == (DWORD64)sample && (ctx->Dr6 & 1) && (ctx->Dr7 & 1);
    ctx->Dr0 = ctx->Dr7 = 0;
    ctx->ContextFlags |= CONTEXT_DEBUG_REGISTERS;
    return EXCEPTION_CONTINUE_EXECUTION;
}

void mainCRTStartup(void) {
    report = CreateFileA("C:\\stratos-xr\\context.txt", GENERIC_WRITE, FILE_SHARE_READ,
                         NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (report == INVALID_HANDLE_VALUE) ExitProcess(1);
    log_line("start\n");
    if (!AddVectoredExceptionHandler(1, handle_step)) ExitProcess(2);
    sample();
    context.ContextFlags = CONTEXT_DEBUG_REGISTERS;
    context.Dr0 = (DWORD64)sample;
    context.Dr7 = 1;
    if (!SetThreadContext(GetCurrentThread(), &context)) ExitProcess(3);
    log_line("set\n");
    context.Dr0 = context.Dr7 = 0;
    if (!GetThreadContext(GetCurrentThread(), &context) ||
        context.Dr0 != (DWORD64)sample || !(context.Dr7 & 1)) ExitProcess(5);
    log_line("get\n");
    sample();
    if (hits != 1 || calls != 2) ExitProcess(6);
    log_line(delivered ? "step\n" : "missing-registers\n");
    if (!GetThreadContext(GetCurrentThread(), &context) || (context.Dr7 & 1)) ExitProcess(7);
    sample();
    if (hits != 1 || calls != 3 || !delivered) ExitProcess(8);
    log_line("result=pass\n");
    CloseHandle(report);
    ExitProcess(0);
}
