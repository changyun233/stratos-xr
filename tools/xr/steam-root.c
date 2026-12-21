// Keep SteamPath for the desktop client intact. The Android shortcut parser
// splits at spaces, so set the lightweight client's full path inside Wine.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

void mainCRTStartup(void)
{
    static const WCHAR image[] = L"C:\\stratos-xr\\dockhost.exe";
    static WCHAR command[] = L"\"C:\\stratos-xr\\dockhost.exe\"";
    static STARTUPINFOW startup;
    PROCESS_INFORMATION process;
    startup.cb = sizeof(startup);
    if (!SetEnvironmentVariableW(L"MADEIRA_STEAM_HOST_CLIENT_DIR", L"C:\\Program Files (x86)\\Steam"))
        ExitProcess(1);
    if (!CreateProcessW(image, command, NULL, NULL, FALSE, 0, NULL, L"C:\\stratos-xr", &startup, &process))
        ExitProcess(2);
    CloseHandle(process.hThread);
    WaitForSingleObject(process.hProcess, INFINITE);
    DWORD result = 1;
    GetExitCodeProcess(process.hProcess, &result);
    CloseHandle(process.hProcess);
    ExitProcess(result);
}
