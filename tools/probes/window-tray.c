/* Experiment for an existing, signed-in StratosUI test prefix.
 * Keep normal Steam authorization, game startup and the user's cloud sync. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#define STEAM L"C:\\StratosUI\\steam.exe "
#define STATE L"C:\\stratos-xr\\"
static STARTUPINFOW start;
static WCHAR client[] = STEAM L"-nocrashdialog -cef-disable-breakpad -cef-disable-gpu "
    L"-cef-disable-gpu-compositing -cef-disable-hang-timeouts -cef-disable-js-logging "
    L"-disable-winh264 -language english -nofriendsui -nochatui -silent";
static WCHAR game[] = STEAM L"-applaunch 2537590 -FastLaunch";
static WCHAR shutdown[] = STEAM L"-shutdown";

#ifdef STRATOS_TRAY_CLOCK
/* A separate diagnostic executable. Use the launcher's existing wakeup
 * instead of adding a Wine process or polling from inside the renderer.
 * Each '+' read from the append-only request file gets one fresh QPC in
 * little-endian nanoseconds. Logging failures must not stop Steam. */
static HANDLE req = INVALID_HANDLE_VALUE, res = INVALID_HANDLE_VALUE;
static ULONGLONG freq;

static void clock_close(void)
{
    if (req != INVALID_HANDLE_VALUE) CloseHandle(req);
    if (res != INVALID_HANDLE_VALUE) CloseHandle(res);
    req = res = INVALID_HANDLE_VALUE;
}

static BOOL qpc_ns(ULONGLONG *result)
{
    LARGE_INTEGER counter;
    if (!QueryPerformanceCounter(&counter) || counter.QuadPart < 0) return FALSE;
    ULONGLONG q = (ULONGLONG)counter.QuadPart;
    if (q / freq >= ~0ULL / 1000000000ULL) return FALSE;
    *result = q / freq * 1000000000ULL + q % freq * 1000000000ULL / freq;
    return TRUE;
}

static void clock_open(void)
{
    static WCHAR path[] = STATE L"clock-0000000000000000.req";
    LARGE_INTEGER f;
    ULONGLONG q;
    if (!QueryPerformanceFrequency(&f) || f.QuadPart <= 0 ||
            (ULONGLONG)f.QuadPart > ~0ULL / 1000000000ULL) return;
    freq = (ULONGLONG)f.QuadPart;
    if (!qpc_ns(&q)) return;
    for (int i = 0; i < 16; i++, q >>= 4)
        path[ARRAYSIZE(path)-6-i] = L"0123456789abcdef"[q & 15];
    req = CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                      CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (req == INVALID_HANDLE_VALUE) return;
    path[ARRAYSIZE(path)-2] = 's';
    res = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL,
                      CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (res == INVALID_HANDLE_VALUE) clock_close();
}

static void clock_poll(void)
{
    static LONGLONG consumed;
    LARGE_INTEGER size;
    DWORD n;
    ULONGLONG stamp;
    char c;
    if (req == INVALID_HANDLE_VALUE) return;
    if (!GetFileSizeEx(req, &size)) { clock_close(); return; }
    if (size.QuadPart == consumed) return;
    if (size.QuadPart != ++consumed || !ReadFile(req, &c, 1, &n, NULL) || n != 1) {
        clock_close();
        return;
    }
    if (c != '+' || !qpc_ns(&stamp) ||
            !WriteFile(res, &stamp, sizeof stamp, &n, NULL) || n != sizeof stamp)
        clock_close();
}
#endif

static HANDLE launch(WCHAR *command)
{
    PROCESS_INFORMATION process;
    if (!CreateProcessW(L"C:\\StratosUI\\steam.exe", command, NULL, NULL, FALSE, 0,
                        NULL, L"C:\\StratosUI", &start, &process))
        return NULL;
    CloseHandle(process.hThread);
    return process.hProcess;
}

static void record(const WCHAR *path, const void *data, DWORD length)
{
    DWORD written;
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE)
        ExitProcess(1);
    BOOL ok = WriteFile(file, data, length, &written, NULL);
    CloseHandle(file);
    if (!ok || written != length)
        ExitProcess(1);
}

void mainCRTStartup(void)
{
    DWORD result;
    BOOL requested = FALSE;
    start.cb = sizeof start;
    HANDLE steam = launch(client);
    if (!steam) {
        record(STATE L"ready", "failed", 6);
        ExitProcess(1);
    }
    record(STATE L"ready", "created", 7);
#ifdef STRATOS_TRAY_CLOCK
    clock_open();
#endif
    for (unsigned i = 0; i < 5000; ++i) {
        if (WaitForSingleObject(steam, 500) != WAIT_TIMEOUT)
            break;
#ifdef STRATOS_TRAY_CLOCK
        clock_poll();
#endif
        if (GetFileAttributesW(STATE L"finish") != INVALID_FILE_ATTRIBUTES) {
            HANDLE command = launch(shutdown);
            if (command)
                CloseHandle(command);
            WaitForSingleObject(steam, 15000);
            break;
        }
        /* Same initial delay as the existing library-window launcher. */
        if (!requested && (i == 100 || GetFileAttributesW(STATE L"play") != INVALID_FILE_ATTRIBUTES)) {
            requested = TRUE;
            DeleteFileW(STATE L"play");
            HANDLE command = launch(game);
            if (command)
                CloseHandle(command);
            else
                record(STATE L"ready", "failed", 6);
        }
    }
#ifdef STRATOS_TRAY_CLOCK
    clock_close();
#endif
    if (!GetExitCodeProcess(steam, &result))
        result = 1;
    CloseHandle(steam);
    record(STATE L"exit", &result, sizeof result);
    ExitProcess(0);
}
