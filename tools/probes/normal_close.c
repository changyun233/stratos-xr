#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <stdio.h>
#include <stdlib.h>

static int is_game(DWORD pid)
{
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) return 0;
    PROCESSENTRY32W entry = { .dwSize = sizeof(entry) };
    BOOL present = Process32FirstW(snapshot, &entry);
    int valid = 0;
    while (present) {
        if (entry.th32ProcessID == pid) {
            valid = lstrcmpiW(entry.szExeFile, L"FlightSimulator2024.exe") == 0;
            break;
        }
        present = Process32NextW(snapshot, &entry);
    }
    CloseHandle(snapshot);
    return valid;
}

int wmain(int argc, wchar_t **argv)
{
    if (argc != 2 || argv[1][0] < L'1' || argv[1][0] > L'9') return 2;
    wchar_t *end;
    unsigned long requested_pid = wcstoul(argv[1], &end, 10);
    if (*end || requested_pid == 0 || !is_game(requested_pid)) return 2;

    FILE *report = fopen("C:\\stratos-xr\\close-proof.txt", "w");
    if (!report) return 2;
    int status = 3;
    HDESK desktop = OpenDesktopW(L"shell", 0, FALSE, DESKTOP_READOBJECTS | DESKTOP_ENUMERATE);
    if (desktop && !SetThreadDesktop(desktop)) {
        CloseDesktop(desktop);
        desktop = NULL;
    }
    HANDLE process = OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, FALSE, requested_pid);
    if (process && is_game(requested_pid)) {
        HWND hwnd = GetForegroundWindow();
        DWORD actual_pid = 0;
        wchar_t cls[32] = {0};
        GetWindowThreadProcessId(hwnd, &actual_pid);
        if (actual_pid == requested_pid && IsWindowVisible(hwnd) && IsWindowEnabled(hwnd)
                && GetClassNameW(hwnd, cls, 32) && lstrcmpW(cls, L"AceApp") == 0
                && WaitForSingleObject(process, 0) == WAIT_TIMEOUT
                && PostMessageW(hwnd, WM_CLOSE, 0, 0)) {
            fprintf(report, "close=requested\ngame-wine-pid=%lu\n", requested_pid);
            fflush(report);
            DWORD code;
            if (WaitForSingleObject(process, 45000) == WAIT_OBJECT_0 && GetExitCodeProcess(process, &code)) {
                fprintf(report, "game-exit=%lu\n", (unsigned long)code);
                status = code == 0 ? 0 : 4;
            } else {
                fprintf(report, "game-exit=unknown\n");
                status = 5;
            }
        }
    }
    if (process) CloseHandle(process);
    if (desktop) CloseDesktop(desktop);
    if (status == 3) fprintf(report, "close=refused\n");
    fclose(report);
    return status;
}
