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
    for (unsigned i = 0; i < 5000; ++i) {
        if (WaitForSingleObject(steam, 500) != WAIT_TIMEOUT)
            break;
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
    if (!GetExitCodeProcess(steam, &result))
        result = 1;
    CloseHandle(steam);
    record(STATE L"exit", &result, sizeof result);
    ExitProcess(0);
}
