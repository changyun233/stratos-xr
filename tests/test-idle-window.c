/* Host-only Win32 fixtures. No Wine process, display, or input device is used. */
#include <assert.h>
#include <stdlib.h>
#define main probe_main
#include "../tools/probes/idle-window.c"
#undef main

static const HWND game = (HWND)1, child = (HWND)2, other = (HWND)3;
static const HDESK shell = (HDESK)4, input = (HDESK)5;
static const HANDLE file = (HANDLE)6;
static HWND active, focus;
static DWORD owner, last;
static LONG compare_status;
static int width, idle_queries, class_queries, fg_calls, lose_at, sleeps, opens;
static BOOL iconic, show, correct_class, readable, io_failure;
static ULONGLONG now;
static char output[2048];

static void reset(void)
{
    active = focus = game;
    owner = 44;
    now = UINT32_MAX + 21ULL;
    last = UINT32_MAX - 4;
    width = 1920;
    idle_queries = class_queries = fg_calls = lose_at = sleeps = opens = 0;
    compare_status = 0;
    iconic = io_failure = FALSE;
    show = correct_class = readable = TRUE;
    output[0] = 0;
}

HDESK WINAPI OpenDesktopA(const char *name, DWORD flags, BOOL inherit, ACCESS_MASK access)
{
    assert(!strcmp(name, "shell") && !flags && !inherit && access == DESKTOP_READOBJECTS);
    return shell;
}
HDESK WINAPI OpenInputDesktop(DWORD flags, BOOL inherit, ACCESS_MASK access)
{
    assert(!flags && !inherit && access == DESKTOP_READOBJECTS);
    return input;
}
BOOL WINAPI SetThreadDesktop(HDESK d) { assert(d == shell); return TRUE; }
DPI_AWARENESS_CONTEXT WINAPI SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT d)
{
    assert(d == DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    return DPI_AWARENESS_CONTEXT_UNAWARE;
}
LONG WINAPI NtCompareObjects(HANDLE a, HANDLE b) { assert(a == shell && b == input); return compare_status; }
BOOL WINAPI CloseDesktop(HDESK d) { assert(d == input); return TRUE; }
HWND WINAPI GetForegroundWindow(void) { ++fg_calls; return lose_at && fg_calls >= lose_at ? other : active; }
DWORD WINAPI GetWindowThreadProcessId(HWND w, DWORD *p) { *p = w == game ? owner : 45; return 79; }
int WINAPI GetClassNameA(HWND w, char *buf, int size)
{
    assert(w == game && size >= 7);
    ++class_queries;
    strcpy(buf, correct_class ? "AceApp" : "other");
    return strlen(buf);
}
BOOL WINAPI IsWindowVisible(HWND w) { assert(w == game); return show; }
BOOL WINAPI IsIconic(HWND w) { assert(w == game); return iconic; }
BOOL WINAPI GetClientRect(HWND w, RECT *r) { assert(w == game); *r = (RECT){0,0,width,1080}; return TRUE; }
BOOL WINAPI GetGUIThreadInfo(DWORD tid, GUITHREADINFO *g)
{
    assert(tid == 79 && g->cbSize == sizeof(*g));
    g->hwndFocus = focus;
    return readable;
}
BOOL WINAPI IsChild(HWND parent, HWND w) { assert(parent == game && w); return w == child; }
BOOL WINAPI GetLastInputInfo(LASTINPUTINFO *i)
{
    assert(i->cbSize == sizeof(*i));
    ++idle_queries;
    i->dwTime = last;
    return TRUE;
}
DWORD WINAPI GetTickCount(void) { return (DWORD)now; }
ULONGLONG WINAPI GetTickCount64(void) { return now; }
void WINAPI Sleep(DWORD ms) { assert(ms > 0 && ms <= 1000); now += ms; ++sleeps; }
BOOL WINAPI QueryPerformanceFrequency(LARGE_INTEGER *q) { q->QuadPart = 10000000; return TRUE; }
BOOL WINAPI QueryPerformanceCounter(LARGE_INTEGER *q) { q->QuadPart = now * 10000; return TRUE; }
HANDLE WINAPI CreateFileA(const char *name, DWORD access, DWORD share, SECURITY_ATTRIBUTES *sa,
                          DWORD how, DWORD flags, HANDLE templ)
{
    assert(!strcmp(name, "C:\\stratos-xr\\idle-window-4294967316000000.csv"));
    assert(access == GENERIC_WRITE && share == FILE_SHARE_READ && !sa && how == CREATE_NEW && !templ);
    assert(flags == FILE_ATTRIBUTE_NORMAL);
    ++opens;
    return file;
}
BOOL WINAPI WriteFile(HANDLE h, const void *p, DWORD n, DWORD *written, OVERLAPPED *ov)
{
    assert(h == file && !ov && n == strlen(p) && n + strlen(output) < sizeof(output));
    strcat(output,p);
    *written = io_failure ? n - 1 : n;
    return TRUE;
}
BOOL WINAPI CloseHandle(HANDLE h) { assert(h == file); return TRUE; }

int main(void)
{
    char *args[] = {"observer","--pid","44","--seconds","2"};
    struct target t = {.shell = shell, .pid = 44};
    struct sample s = {0};
    char row[100];
    DWORD n;
    assert(number("4294967295", UINT32_MAX, &n) && n == UINT32_MAX);
    assert(!number("4294967296", UINT32_MAX, &n) && !number("-1", UINT32_MAX, &n));
    assert(!number("0", UINT32_MAX, &n) && !number("44x", UINT32_MAX, &n));
    reset();
    assert(probe_main(1,args) == 2 && !opens);
    args[4] = "901";
    assert(probe_main(5,args) == 2 && !opens);
    args[4] = "2";
    active = other;
    assert(probe_main(5,args) == 3 && !class_queries && !opens);
    active = game;
    width--;
    assert(probe_main(5,args) == 3 && !opens);
    width++;
    correct_class = FALSE;
    assert(probe_main(5,args) == 3 && !opens);
    correct_class = TRUE;
    iconic = TRUE;
    assert(probe_main(5,args) == 3 && !opens);
    iconic = FALSE;
    compare_status = (LONG)0xc00001ac;
    assert(probe_main(5,args) == 3 && !opens);
    reset();
    assert(bind_target(&t));
    assert(observe(&t,&s) && s.foreground && s.focused && !s.minimized && s.idle_ms == 25);
    focus = child;
    assert(observe(&t,&s) && s.focused);
    active = focus = other;
    iconic = TRUE;
    int previous = idle_queries;
    assert(observe(&t,&s) && !s.foreground && !s.focused && s.minimized && idle_queries == previous);
    format_sample(row, sizeof(row), 123, &s);
    assert(!strcmp(row,"123,0,0,1,\n"));
    active = focus = game;
    iconic = FALSE;
    compare_status = (LONG)0xc00001ac;
    assert(observe(&t,&s) && !s.foreground && s.focused && idle_queries == previous);
    compare_status = -1;
    assert(!observe(&t,&s));
    compare_status = 0;
    lose_at = fg_calls + 2;
    assert(observe(&t,&s) && !s.foreground);
    format_sample(row, sizeof(row), 124, &s);
    assert(!strcmp(row,"124,0,1,0,\n"));
    owner++;
    assert(!observe(&t,&s));
    reset();
    readable = FALSE;
    assert(!observe(&t,&s));
    reset();
    assert(probe_main(5,args) == 0 && opens == 1 && sleeps == 2);
    assert(!strcmp(output, "timestamp_ns,foreground,thread_focus,minimized,last_input_age_ms\n"
                   "4294967316000000,1,1,0,25\n4294968316000000,1,1,0,1025\n4294969316000000,1,1,0,2025\n"));
    reset();
    io_failure = TRUE;
    assert(probe_main(5,args) == 5);
    puts("idle-window offline fixtures passed");
    return 0;
}
