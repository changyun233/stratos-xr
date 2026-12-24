/* SPDX-License-Identifier: MIT */
#include <stdint.h>

static __attribute__((noinline)) uint64_t compute(uint64_t value)
{
    for (unsigned i = 0; i < 31; ++i) {
        value = (value ^ (value << 9)) + i;
        value *= UINT64_C(0x100000001b3);
    }
    return value;
}

#ifdef ORIGIN_WORKER
int DllMainCRTStartup(void *module, unsigned reason, void *reserved)
{
    (void)module;
    (void)reason;
    (void)reserved;
    return 1;
}

__declspec(dllexport) uint64_t origin_worker(uint64_t value)
{
    return compute(value) ^ UINT64_C(0x11);
}
#else
#include <windows.h>
__declspec(dllimport) uint64_t origin_worker(uint64_t value);

void entry(void)
{
    volatile uint64_t seed = UINT64_C(0x7fada742754ea64a);
    char mode[2] = {0};
    if (GetEnvironmentVariableA("STRATOS_ORIGIN_DLL", mode, sizeof(mode)) != 1)
        ExitProcess(1);
    const uint64_t result = mode[0] == '1' ? origin_worker(seed) ^ UINT64_C(0x11) : compute(seed);
    const char success[] = "JIT-ORIGIN PROBE OK\n";
    DWORD bytes;
    if (result != UINT64_C(0x711fc08a4c8483ff))
        ExitProcess(2);
    if (!WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), success, sizeof(success) - 1, &bytes, NULL)
        || bytes != sizeof(success) - 1)
        ExitProcess(3);
    if (GetEnvironmentVariableA("STRATOS_ORIGIN_HOLD", mode, sizeof(mode)) == 1 && mode[0] == '1')
        Sleep(1200);
    ExitProcess(0);
}
#endif
