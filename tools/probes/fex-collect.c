/* Self-contained x86-64 Wine probe. Each worker joins before its slot is reused. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>

#define LANES 4u
#define WAVES 12u
#define STEPS 16384u

struct result {
    uint32_t magic, version, enabled, pid;
    uint32_t waves, lanes, steps, error;
    uint64_t frequency, elapsed;
    uint32_t words[WAVES * LANES];
};
_Static_assert(sizeof(struct result) == 240, "unexpected probe result layout");

static struct result output;
static HANDLE start_gate;
static char path[] = "C:\\stratos-xr\\worker-test-0000000000000000.bin";

static DWORD WINAPI worker(void *arg)
{
    const uint32_t slot = (uint32_t)(uintptr_t)arg;
    if (WaitForSingleObject(start_gate, 15000) != WAIT_OBJECT_0) return 1;
    uint32_t value = 0x79b13642u + slot;
    for (uint32_t i = 0; i < STEPS; ++i) {
        value ^= value << 13;
        value ^= value >> 17;
        value ^= value << 5;
        value += i ^ (slot * 31u);
    }
    output.words[slot] = value;
    return 0;
}

static DWORD run_wave(uint32_t wave)
{
    HANDLE threads[LANES];
    DWORD n = 0;
    start_gate = CreateEventW(NULL, TRUE, FALSE, NULL);
    if (!start_gate) return 1;
    for (; n < LANES; ++n) {
        threads[n] = CreateThread(NULL, 0, worker, (void *)(uintptr_t)(wave * LANES + n), 0, NULL);
        if (!threads[n]) break;
    }
    if (!SetEvent(start_gate)) ExitProcess(2);
    /* In case of an OS error, leave the handles to process teardown. */
    if (n && WaitForMultipleObjects(n, threads, TRUE, 30000) != WAIT_OBJECT_0) ExitProcess(3);
    DWORD failed = n == LANES ? 0 : 4;
    for (DWORD i = 0; i < n; ++i) {
        DWORD code;
        if (!GetExitCodeThread(threads[i], &code) || code != 0) failed = 5;
        CloseHandle(threads[i]);
    }
    CloseHandle(start_gate);
    return failed;
}

void mainCRTStartup(void)
{
    char option[3];
    LARGE_INTEGER freq, begin, end;
    if (GetEnvironmentVariableA("FEX_RPMALLOC_EXIT_COLLECT", option, sizeof(option)) != 1 ||
        (option[0] != '0' && option[0] != '1')) ExitProcess(6);
    if (!QueryPerformanceFrequency(&freq) || !QueryPerformanceCounter(&begin)) ExitProcess(7);
    output.magic = 0x58454653u;
    output.version = 1;
    output.enabled = option[0] - '0';
    output.pid = GetCurrentProcessId();
    output.lanes = LANES;
    output.steps = STEPS;
    output.frequency = freq.QuadPart;
    uint64_t stamp = begin.QuadPart;
    for (unsigned i = 0; i < 16; ++i) {
        path[sizeof(path) - 6 - i] = "0123456789abcdef"[stamp & 15];
        stamp >>= 4;
    }
    for (; output.waves < WAVES; ++output.waves) {
        output.error = run_wave(output.waves);
        if (output.error) break;
    }
    if (!QueryPerformanceCounter(&end)) ExitProcess(8);
    output.elapsed = end.QuadPart - begin.QuadPart;
    HANDLE file = CreateFileA(path, GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) ExitProcess(9);
    DWORD written;
    BOOL complete = WriteFile(file, &output, sizeof(output), &written, NULL) && written == sizeof(output);
    CloseHandle(file);
    ExitProcess(complete ? output.error : 10);
}
