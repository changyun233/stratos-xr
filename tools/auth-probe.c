// Launch the unchanged Steam host and check WinHTTP in the same Android app context.
// No window titles, cookies, redirects, credentials, response bodies or input.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <winhttp.h>

static HANDLE report;

static void line(const char *s)
{
    DWORD n;
    WriteFile(report, s, lstrlenA(s), &n, NULL);
    WriteFile(report, "\n", 1, &n, NULL);
    FlushFileBuffers(report);
}

static void check_host(HINTERNET session, const wchar_t *host, const char *label)
{
    DWORD flags = WINHTTP_DISABLE_COOKIES | WINHTTP_DISABLE_REDIRECTS | WINHTTP_DISABLE_AUTHENTICATION;
    DWORD code = 0, len = sizeof(code);
    char buf[168];
    HINTERNET server = WinHttpConnect(session, host, INTERNET_DEFAULT_HTTPS_PORT, 0);
    HINTERNET req = server ? WinHttpOpenRequest(server, L"HEAD", L"/", NULL, NULL, NULL, WINHTTP_FLAG_SECURE) : NULL;
    if (req && WinHttpSetOption(req, WINHTTP_OPTION_DISABLE_FEATURE, &flags, sizeof(flags)) &&
        WinHttpSendRequest(req, NULL, 0, NULL, 0, 0, 0) && WinHttpReceiveResponse(req, NULL) &&
        WinHttpQueryHeaders(req, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                            NULL, &code, &len, NULL))
        wsprintfA(buf, "host=%s http=%lu", label, code);
    else
        wsprintfA(buf, "host=%s winHttpError=%lu", label, GetLastError());
    line(buf);
    if (req) WinHttpCloseHandle(req);
    if (server) WinHttpCloseHandle(server);
}

void mainCRTStartup(void)
{
#ifndef STRATOS_NET_ONLY
    static const WCHAR image[] = L"C:\\stratos-xr\\dockhost.exe";
    static WCHAR cmd[] = L"C:\\stratos-xr\\dockhost.exe";
    static STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    si.cb = sizeof(si);
    if (!CreateProcessW(image, cmd, NULL, NULL, FALSE, 0, NULL, L"C:\\stratos-xr", &si, &pi))
        ExitProcess(1);
    CloseHandle(pi.hThread);
    if (WaitForSingleObject(pi.hProcess, 18000) != WAIT_TIMEOUT) goto done;
#endif
    report = CreateFileA("C:\\stratos-xr\\connectivity.txt", GENERIC_WRITE, FILE_SHARE_READ,
                         NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
#ifdef STRATOS_NET_ONLY
    if (report == INVALID_HANDLE_VALUE) ExitProcess(1);
#else
    if (report == INVALID_HANDLE_VALUE) goto done;
    WCHAR mode[8];
    if (GetEnvironmentVariableW(L"WINE_OPEN_WITH_ANDROID_BROWSER", mode, 8) == 1 && mode[0] == '1') {
        // The Android listener consumes this reserved name without opening a webpage.
        INT_PTR result = (INT_PTR)ShellExecuteW(NULL, L"open", L"https://stratos-browser-probe.invalid/",
                                                NULL, NULL, SW_SHOWNORMAL);
        line(result > 32 ? "browser=requested" : "browser=dispatch-failed");
    } else line("browser=disabled");
#endif
    HINTERNET session = WinHttpOpen(L"StratosXR connectivity probe", WINHTTP_ACCESS_TYPE_NO_PROXY, NULL, NULL, 0);
    if (session && WinHttpSetTimeouts(session, 4500, 4500, 4500, 4500)) {
        check_host(session, L"login.live.com", "live");
        check_host(session, L"user.auth.xboxlive.com", "xbox");
        check_host(session, L"xsts.auth.xboxlive.com", "xsts");
    } else line("winHttpSetup=failed");
    if (session) WinHttpCloseHandle(session);
#ifdef STRATOS_NET_ONLY
    line("finished");
    CloseHandle(report);
    ExitProcess(0);
#else
    CloseHandle(report);
done:
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD result = 1;
    GetExitCodeProcess(pi.hProcess, &result);
    CloseHandle(pi.hProcess);
    ExitProcess(result);
#endif
}
