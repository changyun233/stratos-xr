/* Check the loaded image. Wine may resolve a builtin before the prefix DLL. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

static BOOL has_shutdown_marker(const BYTE *base)
{
    static const char marker[] = "Queued session shutdown.";
    const IMAGE_DOS_HEADER *dos = (const IMAGE_DOS_HEADER *)base;
    const IMAGE_NT_HEADERS64 *nt;
    const IMAGE_SECTION_HEADER *section;

    if (dos->e_magic != IMAGE_DOS_SIGNATURE || dos->e_lfanew <= 0) return FALSE;
    nt = (const IMAGE_NT_HEADERS64 *)(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE ||
        nt->OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC) return FALSE;

    section = IMAGE_FIRST_SECTION(nt);
    for (WORD i = 0; i < nt->FileHeader.NumberOfSections; ++i, ++section)
    {
        DWORD rva = section->VirtualAddress, size = section->Misc.VirtualSize;
        if (__builtin_memcmp(section->Name, ".rdata\0", IMAGE_SIZEOF_SHORT_NAME)) continue;
        if (!(section->Characteristics & IMAGE_SCN_MEM_READ) ||
            rva > nt->OptionalHeader.SizeOfImage || size > nt->OptionalHeader.SizeOfImage - rva)
            return FALSE;
        for (DWORD j = 0; j + sizeof(marker) - 1 <= size; ++j)
            if (!__builtin_memcmp(base + rva + j, marker, sizeof(marker) - 1)) return TRUE;
    }
    return FALSE;
}

void mainCRTStartup(void)
{
    HANDLE file;
    HMODULE module;
    const char *line = "result=pass\n";
    DWORD written, length;
    UINT status = 1;

    CreateDirectoryW(L"C:\\stratos-xr", NULL);
    file = CreateFileW(L"C:\\stratos-xr\\media-probe.txt", GENERIC_WRITE, FILE_SHARE_READ,
                       NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) ExitProcess(2);
    module = LoadLibraryW(L"mfmediaengine.dll");
    if (!module)
        line = "result=failed\nreason=load-library\n";
    else if (!GetProcAddress(module, "DllGetClassObject"))
        line = "result=failed\nreason=missing-DllGetClassObject\n";
    else if (!GetProcAddress(module, "DllCanUnloadNow"))
        line = "result=failed\nreason=missing-DllCanUnloadNow\n";
    else if (!has_shutdown_marker((const BYTE *)module))
        line = "result=failed\nreason=missing-shutdown-marker\n";
    else
        status = 0;

    length = lstrlenA(line);
    if (!WriteFile(file, line, length, &written, NULL) || written != length) status = 2;
    CloseHandle(file);
    Sleep(3000);
    if (module) FreeLibrary(module);
    ExitProcess(status);
}
