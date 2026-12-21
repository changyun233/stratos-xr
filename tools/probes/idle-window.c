/* Wine desktop observer. No window, input hook, or console is created. */
#define WIN32_LEAN_AND_MEAN
#define WINVER 0x0a00
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

/* In Wine 11, desktop handles are wineserver objects. Compare the two handles
 * without looking up the name of another input desktop. */
NTSYSAPI LONG NTAPI NtCompareObjects(HANDLE first, HANDLE second);

struct target {
    HDESK shell;
    HWND window;
    DWORD pid, tid;
};

struct sample {
    BOOL foreground, focused, minimized;
    DWORD idle_ms;
};

static int number(const char *p, DWORD max, DWORD *out)
{
    DWORD n = 0;
    for (; *p; ++p) {
        if (*p < '0' || *p > '9') return 0;
        DWORD digit = (DWORD)(*p - '0');
        if (n > (max - digit) / 10) return 0;
        n = 10 * n + digit;
    }
    *out = n;
    return n != 0;
}

static int arguments(int argc, char **argv, DWORD *pid, DWORD *seconds)
{
    DWORD duration = 0;
    *pid = 0;
    for (int i = 1; i < argc; i += 2) {
        if (i + 1 >= argc) return 0;
        if (!strcmp(argv[i], "--pid") && !*pid && number(argv[i+1], UINT32_MAX, pid)) continue;
        if (!strcmp(argv[i], "--seconds") && !duration && number(argv[i+1], 900, &duration)) continue;
        return 0;
    }
    *seconds = duration ? duration : 120;
    return *pid != 0;
}

/* A different input desktop can retain our desktop's last active HWND. */
static int shell_is_input(HDESK shell)
{
    HDESK input = OpenInputDesktop(0, FALSE, DESKTOP_READOBJECTS);
    if (!input) return -1;
    LONG status = NtCompareObjects(shell, input);
    CloseDesktop(input);
    if (!status) return 1;
    if (status == (LONG)0xc00001ac) return 0; /* STATUS_NOT_SAME_OBJECT */
    return -1;
}

static int foreground(const struct target *t)
{
    int on_shell = shell_is_input(t->shell);
    return on_shell == 1 ? GetForegroundWindow() == t->window : on_shell;
}

static BOOL full_size(HWND hwnd)
{
    RECT rect;
    return GetClientRect(hwnd, &rect) && rect.right - rect.left == 1920 && rect.bottom - rect.top == 1080;
}

static BOOL bind_target(struct target *t)
{
    char cls[32];
    DWORD pid = 0;
    if (shell_is_input(t->shell) != 1 || !(t->window = GetForegroundWindow())) return FALSE;
    t->tid = GetWindowThreadProcessId(t->window, &pid);
    if (!t->tid || pid != t->pid) return FALSE;
    return GetClassNameA(t->window, cls, sizeof(cls)) && !strcmp(cls, "AceApp") &&
            IsWindowVisible(t->window) && !IsIconic(t->window) && full_size(t->window) && foreground(t) == 1;
}

static BOOL observe(const struct target *t, struct sample *s)
{
    DWORD pid = 0;
    GUITHREADINFO gui = {.cbSize = sizeof(gui)};
    LASTINPUTINFO last = {.cbSize = sizeof(last)};
    if (GetWindowThreadProcessId(t->window, &pid) != t->tid || pid != t->pid) return FALSE;
    int fg = foreground(t);
    if (fg < 0 || !GetGUIThreadInfo(t->tid, &gui)) return FALSE;
    s->minimized = IsIconic(t->window);
    s->focused = gui.hwndFocus == t->window || (gui.hwndFocus && IsChild(t->window, gui.hwndFocus));
    s->foreground = FALSE;
    if (fg) {
        if (!full_size(t->window) || !GetLastInputInfo(&last)) return FALSE;
        s->idle_ms = (DWORD)(GetTickCount() - last.dwTime);
        fg = foreground(t);
        if (fg < 0) return FALSE;
        s->foreground = fg;
    }
    return GetWindowThreadProcessId(t->window, &pid) == t->tid && pid == t->pid;
}

static BOOL qpc_ns(uint64_t frequency, uint64_t *ns)
{
    LARGE_INTEGER now;
    if (!QueryPerformanceCounter(&now) || now.QuadPart < 0) return FALSE;
    uint64_t q = (uint64_t)now.QuadPart;
    *ns = q / frequency * 1000000000ULL + q % frequency * 1000000000ULL / frequency;
    return TRUE;
}

static BOOL write_text(HANDLE out, const char *text)
{
    DWORD n = (DWORD)strlen(text), written = 0;
    return WriteFile(out, text, n, &written, NULL) && written == n;
}

static void format_sample(char *buf, size_t size, uint64_t ns, const struct sample *s)
{
    char age[16] = "";
    if (s->foreground) snprintf(age, sizeof(age), "%lu", (unsigned long)s->idle_ms);
    snprintf(buf, size, "%llu,%d,%d,%d,%s\n", (unsigned long long)ns,
             !!s->foreground, !!s->focused, !!s->minimized, age);
}

int main(int argc, char **argv)
{
    DWORD seconds;
    struct target t = {0};
    struct sample s = {0};
    LARGE_INTEGER frequency;
    uint64_t ns;
    char text[128];
    if (!arguments(argc, argv, &t.pid, &seconds)) return 2;
    t.shell = OpenDesktopA("shell", 0, FALSE, DESKTOP_READOBJECTS);
    /* This associates only our own windowless thread with the existing desktop. */
    if (!t.shell || !SetThreadDesktop(t.shell) ||
        !SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) || !bind_target(&t))
        return 3;
    if (!QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0 ||
        (uint64_t)frequency.QuadPart > UINT64_MAX / 1000000000ULL ||
        !qpc_ns((uint64_t)frequency.QuadPart, &ns)) return 4;
    snprintf(text, sizeof(text), "C:\\stratos-xr\\idle-window-%llu.csv", (unsigned long long)ns);
    HANDLE out = CreateFileA(text, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out == INVALID_HANDLE_VALUE) return 5;
    int result = 5;
    if (write_text(out, "timestamp_ns,foreground,thread_focus,minimized,last_input_age_ms\n")) {
        ULONGLONG start = GetTickCount64(), end = start + (ULONGLONG)seconds * 1000;
        for (;;) {
            if (!observe(&t, &s) || !qpc_ns((uint64_t)frequency.QuadPart, &ns)) { result = 4; break; }
            format_sample(text, sizeof(text), ns, &s);
            if (!write_text(out, text)) break;
            ULONGLONG now = GetTickCount64();
            if (now >= end) { result = 0; break; }
            /* Skip missed slots after preemption, preserving their real timestamps. */
            Sleep((DWORD)(1000 - (now - start) % 1000));
        }
    }
    if (!CloseHandle(out)) return 5;
    return result;
}
