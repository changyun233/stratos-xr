// Diagnostic WinHandler probe in xuser-4. Build with -DGAMEPID=<verified Wine PID>.
// Only ordinary ACE worker threads participate. No process-wide affinity change.
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <tlhelp32.h>
#include <stdio.h>

int main(void) {
    FILE *out = fopen("C:\\stratos-xr\\vr\\direct\\IRpool.txt", "w");
    if (!out)
        return 1;
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0), threads[7];
    DWORD_PTR masks[7];
    int n = 0;
    THREADENTRY32 t = {.dwSize = sizeof(t)};
    if (snap == INVALID_HANDLE_VALUE || !Thread32First(snap, &t))
        return 2;
    do {
        if (t.th32OwnerProcessID != GAMEPID)
            continue;
        HANDLE h = OpenThread(THREAD_QUERY_INFORMATION | THREAD_SET_INFORMATION, FALSE, t.th32ThreadID);
        if (!h)
            continue;
        WCHAR *name = NULL;
        if (GetProcessIdOfThread(h) == GAMEPID && SUCCEEDED(GetThreadDescription(h, &name)) && name &&
            !wcsncmp(name, L"ACE: WorkerThr", 14)) {
            if (n == 7)
                return 3;
            threads[n++] = h;
        } else {
            CloseHandle(h);
        }
        LocalFree(name);
    } while (Thread32Next(snap, &t));
    CloseHandle(snap);
    if (n != 7)
        return 4;
    for (int j = 0; j < 2; j++) {
        if (j)
            Sleep(13000);
        int failed = 0;
        for (int i = 0; i < n; i++) {
            masks[i] = SetThreadAffinityMask(threads[i], 15);
            failed |= !masks[i];
            fprintf(out, " %llu", (unsigned long long)masks[i]);
        }
        fprintf(out, " restrict\n");
        fflush(out);
        if (!failed)
            Sleep(14000);
        for (int i = 0; i < n; i++) {
            if (masks[i]) {
                DWORD_PTR prior = SetThreadAffinityMask(threads[i], masks[i]);
                failed |= !prior;
                fprintf(out, " %llu", (unsigned long long)prior);
            }
        }
        fprintf(out, " %s\n", failed ? "failed" : "restored");
        fflush(out);
        if (failed)
            return 5;
    }
    return 0;
}
