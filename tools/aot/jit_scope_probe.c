// SPDX-License-Identifier: MIT
#include <windows.h>

static __attribute__((noreturn)) void probe_exit(DWORD status)
{
    char mode[2];
    if (status == 0 &&
        GetEnvironmentVariableA("STRATOS_SCOPE_DIRECT_EXIT", mode, sizeof(mode)) == 1 &&
        mode[0] == '1')
    {
        if (!TerminateProcess(GetCurrentProcess(), 0))
            ExitProcess(4);
        for (;;)
            Sleep(INFINITE);
    }
    ExitProcess(status);
}

#define ExitProcess probe_exit
#include "jit_origin_probe.c"
