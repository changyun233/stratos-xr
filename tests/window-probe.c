/* Host-side Win32 query fixtures. No Wine process or display is opened. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

/* Use the host varargs ABI. The two new report lines use only int and strings. */
#define wsprintfA sprintf
#include "../tools/msfs-window.c"

static const HWND ace = (HWND)1, child = (HWND)2, other = (HWND)3;
static char output[160];
static DWORD rate = 60, fields = DM_DISPLAYFREQUENCY;
static BOOL have_mode = TRUE, have_info = TRUE, primary;
static HWND active, focus;

BOOL WINAPI WriteFile(HANDLE file, const void *data, DWORD count, DWORD *written, OVERLAPPED *async)
{
    assert(file == report && !async && count < sizeof(output) && !output[0]);
    memcpy(output, data, count);
    output[count] = 0;
    *written = count;
    return TRUE;
}

HMONITOR WINAPI MonitorFromWindow(HWND hwnd, DWORD flags)
{
    assert(hwnd == ace && flags == MONITOR_DEFAULTTONULL);
    return primary ? NULL : (HMONITOR)1;
}

BOOL WINAPI GetMonitorInfoW(HMONITOR monitor, MONITORINFO *info)
{
    assert(monitor == (HMONITOR)1 && info->cbSize == sizeof(MONITORINFOEXW));
    ((MONITORINFOEXW *)info)->szDevice[0] = 'X';
    return TRUE;
}

BOOL WINAPI EnumDisplaySettingsW(const WCHAR *device, DWORD index, DEVMODEW *mode)
{
    assert(primary ? !device : device && device[0] == 'X');
    assert(index == ENUM_CURRENT_SETTINGS && mode->dmSize == sizeof(*mode));
    mode->dmFields = fields;
    mode->dmPelsWidth = 1920;
    mode->dmPelsHeight = 1080;
    mode->dmDisplayFrequency = rate;
    return have_mode;
}

BOOL WINAPI GetGUIThreadInfo(DWORD tid, GUITHREADINFO *info)
{
    assert(tid == 42 && info->cbSize == sizeof(*info));
    info->hwndActive = active;
    info->hwndFocus = focus;
    return have_info;
}

BOOL WINAPI IsChild(HWND parent, HWND candidate)
{
    assert(parent == ace && candidate);
    return candidate == child;
}

static void expect(const char *line)
{
    assert(!strcmp(output, line));
    output[0] = 0;
}

int main(void)
{
    display_mode(ace);
    expect("guestDisplay=window mode=1920x1080 refreshHz=60\n");
    primary = TRUE;
    rate = 72;
    display_mode(NULL);
    expect("guestDisplay=primary mode=1920x1080 refreshHz=72\n");
    display_mode(ace);
    expect("guestDisplay=primary mode=1920x1080 refreshHz=72\n");
    for (rate = 0; rate < 2; ++rate) {
        display_mode(ace);
        expect("guestDisplay=primary mode=1920x1080 refreshHz=unknown\n");
    }
    rate = 90;
    fields = 0;
    display_mode(ace);
    expect("guestDisplay=primary mode=1920x1080 refreshHz=unknown\n");
    have_mode = FALSE;
    display_mode(ace);
    expect("guestDisplay=unknown refreshHz=unknown\n");

    active = focus = ace;
    thread_focus(ace, 42);
    expect("aceThreadActive=1 aceThreadFocus=window\n");
    focus = child;
    thread_focus(ace, 42);
    expect("aceThreadActive=1 aceThreadFocus=child\n");
    active = focus = other;
    thread_focus(ace, 42);
    expect("aceThreadActive=0 aceThreadFocus=other\n");
    active = focus = NULL;
    thread_focus(ace, 42);
    expect("aceThreadActive=0 aceThreadFocus=none\n");
    have_info = FALSE;
    thread_focus(ace, 42);
    expect("aceThreadActive=unknown aceThreadFocus=unknown\n");
    return 0;
}
