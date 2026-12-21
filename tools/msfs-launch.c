// Diagnostic launcher for the unmodified Steam build. Do not start Steam,
// substitute Steam DLLs or copy desktop sign-in state.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdbool.h>

static HANDLE report;

static void record(const char *name, DWORD value)
{
    char buf[128];
    DWORD written;
    int len = wsprintfA(buf, "%s=0x%08X\n", name, value);
    WriteFile(report, buf, len, &written, NULL);
    FlushFileBuffers(report);
}

void mainCRTStartup(void)
{
    static const WCHAR directory[] = L"C:\\stratos-xr\\MSFS2024";
    static WCHAR command[] = L"C:\\stratos-xr\\MSFS2024\\FlightSimulator2024.exe";
    static STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    DWORD result;
    report = CreateFileA("C:\\stratos-xr\\launch.txt", GENERIC_WRITE, FILE_SHARE_READ,
                         NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (report == INVALID_HANDLE_VALUE)
        ExitProcess(1);

    if (!SetCurrentDirectoryW(directory)) {
        record("GameDirectoryError", GetLastError());
        ExitProcess(1);
    }
    HMODULE api = LoadLibraryW(L"C:\\stratos-xr\\MSFS2024\\steam_api64.dll");
    if (api) {
        bool (*running)(void) = (void *)GetProcAddress(api, "SteamAPI_IsSteamRunning");
        bool (*init)(void) = (void *)GetProcAddress(api, "SteamAPI_Init");
        void (*shutdown_api)(void) = (void *)GetProcAddress(api, "SteamAPI_Shutdown");
        if (running)
            record("SteamAPI_IsSteamRunning", running());
        if (init && shutdown_api) {
            bool ready = init();
            record("SteamAPI_Init", ready);
            if (ready)
                shutdown_api();
        }
        FreeLibrary(api);
    } else {
        record("SteamDllError", GetLastError());
    }

    si.cb = sizeof(si);
    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE, 0, NULL, directory, &si, &pi)) {
        record("CreateProcessError", GetLastError());
        ExitProcess(1);
    }
    record("guestPid", pi.dwProcessId);
    CloseHandle(pi.hThread);
    if (WaitForSingleObject(pi.hProcess, INFINITE) != WAIT_OBJECT_0 ||
        !GetExitCodeProcess(pi.hProcess, &result)) {
        record("WaitError", GetLastError());
        ExitProcess(1);
    }
    record("exitCode", result);
    CloseHandle(pi.hProcess);
    CloseHandle(report);
    ExitProcess(result);
}
