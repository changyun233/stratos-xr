// Resize only the companion window on the Wine shell desktop. Never touch the
// OpenXR preview, its stacking order, or keyboard focus.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>

static HWND game, preview;
static DWORD pid;

static BOOL CALLBACK find_window(HWND hwnd, LPARAM param)
{
    (void)param;
    DWORD owner;
    WCHAR cls[64];
    GetWindowThreadProcessId(hwnd, &owner);
    if (owner != pid || !IsWindowVisible(hwnd) || !GetClassNameW(hwnd, cls, 64)) return TRUE;
    if (!lstrcmpW(cls, L"AceApp")) game = hwnd;
    if (!lstrcmpW(cls, L"OpenXR Simulator")) preview = hwnd;
    return TRUE;
}

void mainCRTStartup(void)
{
    static PROCESSENTRY32W entry;
    HDESK desktop = OpenDesktopW(L"shell", 0, FALSE, DESKTOP_READOBJECTS | DESKTOP_ENUMERATE |
                                DESKTOP_CREATEWINDOW | DESKTOP_WRITEOBJECTS);
    if (!desktop || !SetThreadDesktop(desktop)) ExitProcess(1);
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    entry.dwSize = sizeof(entry);
    if (snapshot == INVALID_HANDLE_VALUE || !Process32FirstW(snapshot, &entry)) ExitProcess(2);
    do {
        if (lstrcmpiW(entry.szExeFile, L"FlightSimulator2024.exe")) continue;
        if (pid) ExitProcess(2);
        pid = entry.th32ProcessID;
    } while (Process32NextW(snapshot, &entry));
    CloseHandle(snapshot);
    EnumWindows(find_window, 0);
    RECT before, client, after;
    if (!game || !preview || !IsWindowEnabled(game) || IsIconic(game) || !GetWindowRect(game, &before)
        || !GetClientRect(game, &client)) ExitProcess(3);
    int w = before.right - before.left, h = before.bottom - before.top;
    int x = before.left, y = before.top;
    const char *saved = "C:\\stratos-xr\\vr\\previous-mirror.bin";
    HANDLE backup;
    DWORD n;
#ifdef MIRROR_RESTORE
    backup = CreateFileA(saved, GENERIC_READ, 0, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    RECT original;
    if (backup == INVALID_HANDLE_VALUE || GetFileSize(backup, NULL) != sizeof(original)
        || !ReadFile(backup, &original, sizeof(original), &n, NULL)
        || n != sizeof(original)) ExitProcess(4);
    CloseHandle(backup);
    x = original.left;
    y = original.top;
    if (x < -100 || x > 1280 || y < -100 || y > 720 ||
        original.right < x + 640 || original.right > x + 1320 ||
        original.bottom < y + 360 || original.bottom > y + 760) ExitProcess(4);
    w = original.right - x;
    h = original.bottom - y;
#else
    if (client.right < 960 || client.bottom < 540 || !(GetWindowLongW(game, GWL_STYLE) & WS_CAPTION))
        ExitProcess(4);
    backup = CreateFileA(saved, GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (backup == INVALID_HANDLE_VALUE || !WriteFile(backup, &before, sizeof(before), &n, NULL)
        || n != sizeof(before)) ExitProcess(4);
    CloseHandle(backup);
    w += 640 - client.right;
    h += 360 - client.bottom;
#endif
    if (!SetWindowPos(game, NULL, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS)) ExitProcess(5);
    Sleep(2000);
    if (!GetClientRect(game, &after)) ExitProcess(6);
#ifdef MIRROR_RESTORE
    RECT restored;
    if (!GetWindowRect(game, &restored) || !EqualRect(&original, &restored)) ExitProcess(6);
    // Keep the last restored rectangle, and allow a new CREATE_NEW snapshot.
    if (!MoveFileExA(saved, "C:\\stratos-xr\\vr\\previous-mirror.restored.bin",
                     MOVEFILE_REPLACE_EXISTING)) ExitProcess(6);
#else
    if (after.right >= client.right && after.bottom >= client.bottom) ExitProcess(6);
#endif
    char message[100];
    wsprintfA(message, "MSFS mirror %ldx%ld -> %ldx%ld\n", client.right, client.bottom, after.right, after.bottom);
    HANDLE report = CreateFileA("C:\\stratos-xr\\mirror.txt", GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (report == INVALID_HANDLE_VALUE) ExitProcess(7);
    WriteFile(report, message, lstrlenA(message), &n, NULL);
    CloseHandle(report);
    ExitProcess(0);
}
