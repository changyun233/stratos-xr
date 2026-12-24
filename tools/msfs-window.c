// Read-only by default. Focus mode cannot send keystrokes. Never read login fields.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <shlwapi.h>

#if defined(STRATOS_VR_TOGGLE) || defined(STRATOS_FOCUS) || defined(STRATOS_PRESS_START) || defined(STRATOS_PRESS_CONTINUE)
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

#if !defined(STRATOS_VR_TOGGLE) && !defined(STRATOS_FOCUS) && !defined(STRATOS_PRESS_START) && !defined(STRATOS_PRESS_CONTINUE)
static BOOL saw_ace;

/* Report Wine's current display mode, not the Android panel or X11 MSC. */
static void display_mode(HWND hwnd)
{
    MONITORINFOEXW info = {0};
    DEVMODEW mode = {0};
    const WCHAR *device = NULL;
    char buf[128], rate[16] = "unknown";

    if (hwnd) {
        HMONITOR monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL);
        info.cbSize = sizeof(info);
        if (monitor && GetMonitorInfoW(monitor, (MONITORINFO *)&info) && info.szDevice[0])
            device = info.szDevice;
    }
    mode.dmSize = sizeof(mode);
    if (!EnumDisplaySettingsW(device, ENUM_CURRENT_SETTINGS, &mode)) {
        line("guestDisplay=unknown refreshHz=unknown\n");
        return;
    }
    /* Win32 reserves 0 and 1 for the hardware default. */
    if ((mode.dmFields & DM_DISPLAYFREQUENCY) && mode.dmDisplayFrequency > 1)
        wsprintfA(rate, "%u", (UINT)mode.dmDisplayFrequency);
    wsprintfA(buf, "guestDisplay=%s mode=%ux%u refreshHz=%s\n",
              device ? "window" : "primary", (UINT)mode.dmPelsWidth, (UINT)mode.dmPelsHeight, rate);
    line(buf);
}

/* The game's queue can retain focus even if it isn't the foreground queue. */
static void thread_focus(HWND hwnd, DWORD tid)
{
    GUITHREADINFO info = {0};
    char buf[96];
    info.cbSize = sizeof(info);
    if (!tid || !GetGUIThreadInfo(tid, &info)) {
        line("aceThreadActive=unknown aceThreadFocus=unknown\n");
        return;
    }
    const char *focus = !info.hwndFocus ? "none" : info.hwndFocus == hwnd ? "window" :
                        IsChild(hwnd, info.hwndFocus) ? "child" : "other";
    wsprintfA(buf, "aceThreadActive=%d aceThreadFocus=%s\n", info.hwndActive == hwnd, focus);
    line(buf);
}
#endif

static BOOL CALLBACK inspect(HWND hwnd, LPARAM unused)
{
    DWORD pid;
    RECT rect;
    char cls[96] = {0}, buf[220];
    (void)unused;
    DWORD tid = GetWindowThreadProcessId(hwnd, &pid);
    if (!tid || pid != game || !IsWindowVisible(hwnd) || !GetWindowRect(hwnd, &rect)) return TRUE;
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
#if defined(STRATOS_VR_TOGGLE) || defined(STRATOS_FOCUS) || defined(STRATOS_PRESS_START) || defined(STRATOS_PRESS_CONTINUE)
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
#if defined(STRATOS_FOCUS)
                handled = TRUE;
                line("gameFocused=yes\n");
#elif defined(STRATOS_PRESS_START) || defined(STRATOS_PRESS_CONTINUE)
                RECT client = {0};
                if (!GetClientRect(hwnd, &client) || client.right <= 0 || client.bottom <= 0)
                    return FALSE;
                POINT pos = {
#if defined(STRATOS_PRESS_CONTINUE)
                    (client.right * 560) / 1280,
                    (client.bottom * 425) / 720,
#else
                    (client.right * 1150) / 1280,
                    (client.bottom * 675) / 720,
#endif
                };
                POINT target = pos;
                if (!ClientToScreen(hwnd, &pos) || !SetCursorPos(pos.x, pos.y))
                    return FALSE;
                Sleep(350);
                if (GetForegroundWindow() != hwnd || !GetCursorPos(&pos))
                    return FALSE;
                ScreenToClient(hwnd, &pos);
                wsprintfA(buf, "cursor %d %d\n", pos.x, pos.y);
                line(buf);
                if (pos.x != target.x || pos.y != target.y)
                    return FALSE;
                /* Click 1 wakes/highlights the button; click 2 activates it. */
                for (int pass = 0; pass < 2; ++pass) {
                    INPUT btn = {0};
                    btn.type = INPUT_MOUSE;
                    btn.mi.dwFlags = MOUSEEVENTF_LEFTDOWN;
                    if (!SendInput(1, &btn, sizeof(btn)))
                        return FALSE;
                    Sleep(140);
                    btn.mi.dwFlags = MOUSEEVENTF_LEFTUP;
                    SendInput(1, &btn, sizeof(btn));
                    if (pass == 0)
                        Sleep(450);
                }
                handled = TRUE;
#if defined(STRATOS_PRESS_CONTINUE)
                line("Continue sent to game\n");
#else
                line("Start sent to game\n");
#endif
#elif defined(STRATOS_VR_CENTER)
                INPUT key = {0};
                key.type = INPUT_KEYBOARD;
                key.ki.wVk = VK_LSHIFT;
                key.ki.wScan = MapVirtualKeyW(VK_LSHIFT, MAPVK_VK_TO_VSC);
                handled = TRUE;
                if (SendInput(1, &key, sizeof(key))) {
                    Sleep(400);
                    key.ki.dwFlags = KEYEVENTF_KEYUP;
                    if (SendInput(1, &key, sizeof(key))) line("Shift sent to game\n");
                    else SendInput(1, &key, sizeof(key));
                }
#else
                INPUT keys[4] = {0};
                for (int i = 0; i < 4; ++i) keys[i].type = INPUT_KEYBOARD;
                keys[0].ki.wVk = keys[3].ki.wVk = VK_LCONTROL;
                keys[0].ki.wScan = keys[3].ki.wScan = MapVirtualKeyW(VK_LCONTROL, MAPVK_VK_TO_VSC);
                keys[1].ki.wVk = keys[2].ki.wVk = VK_TAB;
                keys[1].ki.wScan = keys[2].ki.wScan = MapVirtualKeyW(VK_TAB, MAPVK_VK_TO_VSC);
                keys[2].ki.dwFlags = keys[3].ki.dwFlags = KEYEVENTF_KEYUP;
                handled = TRUE;
                // Hold LCtrl across at least one frame before pressing Tab so RawInput/DirectInput latches modifier.
                UINT d0 = SendInput(1, &keys[0], sizeof(INPUT));
                if (d0) Sleep(80);
                UINT d1 = d0 ? SendInput(1, &keys[1], sizeof(INPUT)) : 0;
                if (d1) Sleep(180);
                UINT u1 = d1 ? SendInput(1, &keys[2], sizeof(INPUT)) : 0;
                if (u1) Sleep(60);
                UINT u0 = d0 ? SendInput(1, &keys[3], sizeof(INPUT)) : 0;
                if (d0 == 1 && d1 == 1 && u1 == 1 && u0 == 1) {
                    line("Ctrl+Tab sent to game\n");
                } else {
                    DWORD err = GetLastError();
                    wsprintfA(buf, "keyEvents=%u error=%lu\n", d0 + d1 + u1 + u0, err);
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
#if !defined(STRATOS_VR_TOGGLE) && !defined(STRATOS_FOCUS) && !defined(STRATOS_PRESS_START) && !defined(STRATOS_PRESS_CONTINUE)
    if (!lstrcmpA(cls, "AceApp")) {
        saw_ace = TRUE;
        // Wine thread IDs identify the corresponding FEX statistics slot.
        // They are separate from Android's thread IDs used by Perfetto.
        wsprintfA(buf, "aceWineTid=%lu\n", tid);
        line(buf);
        display_mode(hwnd);
        thread_focus(hwnd, tid);
    }
#endif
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
#if defined(STRATOS_VR_TOGGLE) || defined(STRATOS_FOCUS) || defined(STRATOS_PRESS_START) || defined(STRATOS_PRESS_CONTINUE)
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
#if defined(STRATOS_VR_TOGGLE) || defined(STRATOS_FOCUS) || defined(STRATOS_PRESS_START) || defined(STRATOS_PRESS_CONTINUE)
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
#if !defined(STRATOS_VR_TOGGLE) && !defined(STRATOS_FOCUS) && !defined(STRATOS_PRESS_START) && !defined(STRATOS_PRESS_CONTINUE)
    if (!saw_ace && desktop && GetThreadDesktop(GetCurrentThreadId()) == desktop) display_mode(NULL);
#endif
    wsprintfA(buf, "gamePid=%lu visible=%u dialogs=%u\n", game, visible, dialogs);
    line(buf);
    CloseHandle(report);
    ExitProcess(game ? 0 : 2);
}
