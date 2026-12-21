// Read-only by default. Focus mode cannot send keystrokes. Never read login fields.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <shlwapi.h>

#if defined(STRATOS_VR_TOGGLE) || defined(STRATOS_FOCUS)
static BOOL handled;
static BOOL defaultInput;
static HDESK gameDesktop;
#endif
static DWORD game;
static HANDLE report;
static unsigned visible, dialogs;

static BOOL CALLBACK shader_error(HWND child, LPARAM found)
{
    char cls[32], text[512];
    if (GetClassNameA(child, cls, sizeof(cls)) && !lstrcmpiA(cls, "Static") &&
        GetWindowTextA(child, text, sizeof(text)) && StrStrIA(text, "6.7") &&
        StrStrIA(text, "shader") && StrStrIA(text, "not supported"))
        *(BOOL *)found = TRUE;
    return TRUE;
}

static void line(const char *s)
{
    DWORD bytes;
    WriteFile(report, s, lstrlenA(s), &bytes, NULL);
}

static BOOL CALLBACK inspect(HWND hwnd, LPARAM unused)
{
    DWORD pid;
    RECT rect;
    char cls[96] = {0}, buf[220];
    (void)unused;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid != game || !IsWindowVisible(hwnd) || !GetWindowRect(hwnd, &rect)) return TRUE;
    GetClassNameA(hwnd, cls, sizeof(cls));
    if (!lstrcmpA(cls, "#32770")) {
        BOOL found = FALSE;
        ++dialogs;
        EnumChildWindows(hwnd, shader_error, (LPARAM)&found);
        if (found) line("error=unsupportedShaderModel67\n");
    }
    if (!lstrcmpA(cls, "AceApp")) {
        // A snapshot of the message pump, independent of guest frame delivery.
        DWORD_PTR ignored;
        DWORD start = GetTickCount();
        SetLastError(0);
        LRESULT responded = SendMessageTimeoutA(hwnd, WM_NULL, 0, 0,
                SMTO_BLOCK | SMTO_ABORTIFHUNG, 2000, &ignored);
        DWORD error = responded ? 0 : GetLastError();
        wsprintfA(buf, "messagePump=%s elapsedMs=%lu error=%lu minimized=%d\n",
                  responded ? "responded" : "no_reply", GetTickCount() - start,
                  error, IsIconic(hwnd));
        line(buf);
#if defined(STRATOS_VR_TOGGLE) || defined(STRATOS_FOCUS)
        if (!handled && responded && IsWindowEnabled(hwnd) && !IsIconic(hwnd)) {
            // Wine may leave keyboard focus on Default after a cold start.
            // Only activate this prefix's named desktop containing AceApp.
            if (defaultInput && gameDesktop) {
                if (!SwitchDesktop(gameDesktop)) {
                    line("gameDesktopActivation=failed\n");
                    return FALSE;
                }
                line("gameDesktopActivation=shell\n");
            }
            if (hwnd != GetForegroundWindow()) {
                SetForegroundWindow(hwnd);
                for (int i = 0; i < 20 && hwnd != GetForegroundWindow(); ++i) Sleep(50);
            }
            if (hwnd == GetForegroundWindow() && IsWindowEnabled(hwnd) && !IsIconic(hwnd)) {
#ifdef STRATOS_FOCUS
                handled = TRUE;
                line("gameFocused=yes\n");
#else
                INPUT keys[4] = {0};
                for (int i = 0; i < 4; ++i) keys[i].type = INPUT_KEYBOARD;
                keys[0].ki.wVk = keys[3].ki.wVk = VK_CONTROL;
                keys[1].ki.wVk = keys[2].ki.wVk = VK_TAB;
                keys[2].ki.dwFlags = keys[3].ki.dwFlags = KEYEVENTF_KEYUP;
                handled = TRUE;
                // A busy game can poll key state only once per long frame.
                UINT down = SendInput(2, keys, sizeof(INPUT));
                if (down) Sleep(180);
                UINT up = down ? SendInput(2, keys + 2, sizeof(INPUT)) : 0;
                if (down == 2 && up == 2) {
                    line("Ctrl+Tab sent to game\n");
                } else {
                    DWORD err = GetLastError();
                    if (down && up < 2) SendInput(2, keys + 2, sizeof(INPUT));
                    wsprintfA(buf, "keyEvents=%u error=%lu\n", down + up, err);
                    line(buf);
                }
#endif
            }
        }
#endif
    }
    ++visible;
    wsprintfA(buf, "class=%s size=%ldx%ld enabled=%d foreground=%d\n", cls,
              rect.right - rect.left, rect.bottom - rect.top, IsWindowEnabled(hwnd),
              hwnd == GetForegroundWindow());
    line(buf);
    return TRUE;
}

void mainCRTStartup(void)
{
    static PROCESSENTRY32W entry;
    char buf[128];
    report = CreateFileA("C:\\stratos-xr\\window.txt", GENERIC_WRITE, FILE_SHARE_READ,
                         NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (report == INVALID_HANDLE_VALUE) ExitProcess(1);
    DWORD access = DESKTOP_READOBJECTS | DESKTOP_ENUMERATE | DESKTOP_CREATEWINDOW | DESKTOP_WRITEOBJECTS;
#if defined(STRATOS_VR_TOGGLE) || defined(STRATOS_FOCUS)
    access |= DESKTOP_SWITCHDESKTOP;
#endif
    HDESK desktop = OpenDesktopW(L"shell", 0, FALSE, access);
    if (desktop && SetThreadDesktop(desktop)) line("desktop=shell\n");
    HDESK input = OpenInputDesktop(0, FALSE, DESKTOP_READOBJECTS);
    WCHAR inputName[96] = {0};
    DWORD needed;
    if (input && GetUserObjectInformationW(input, UOI_NAME, inputName, sizeof(inputName), &needed)) {
        if (!lstrcmpiW(inputName, L"shell")) line("inputDesktop=shell\n");
        else if (!lstrcmpiW(inputName, L"Default")) line("inputDesktop=default\n");
        else line("inputDesktop=other\n");
    }
    if (input) CloseDesktop(input);
#if defined(STRATOS_VR_TOGGLE) || defined(STRATOS_FOCUS)
    if (!desktop || GetThreadDesktop(GetCurrentThreadId()) != desktop) ExitProcess(3);
    if (lstrcmpiW(inputName, L"shell") && lstrcmpiW(inputName, L"Default")) ExitProcess(4);
    gameDesktop = desktop;
    defaultInput = !lstrcmpiW(inputName, L"Default");
#endif
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    entry.dwSize = sizeof(entry);
    if (snapshot != INVALID_HANDLE_VALUE && Process32FirstW(snapshot, &entry)) {
        do {
            if (lstrcmpiW(entry.szExeFile, L"FlightSimulator2024.exe")) continue;
            game = entry.th32ProcessID;
            EnumWindows(inspect, 0);
        } while (Process32NextW(snapshot, &entry));
    }
    if (snapshot != INVALID_HANDLE_VALUE) CloseHandle(snapshot);
    wsprintfA(buf, "gamePid=%lu visible=%u dialogs=%u\n", game, visible, dialogs);
    line(buf);
    CloseHandle(report);
    ExitProcess(game ? 0 : 2);
}
