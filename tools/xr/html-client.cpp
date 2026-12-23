// Win32 client-side browser backend. All non-HTML calls go to Valve's client.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <cstring>
#include "steam_api.h"

ISteamClient *sxr_client(ISteamClient *);
ISteamHTMLSurface *sxr_surface();
void sxr_pump();
bool sxr_owns(SteamAPICall_t);

#ifdef SXR_TEST_CLIENT
void sxr_log(const char *literal);
#else
void sxr_log(const char *literal) {
    HANDLE f = CreateFileW(L"C:\\stratos-xr\\vr\\direct\\surface.log", FILE_APPEND_DATA,
        FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (f == INVALID_HANDLE_VALUE) return;
    DWORD n;
    WriteFile(f, literal, DWORD(strlen(literal)), &n, nullptr);
    WriteFile(f, "\n", 1, &n, nullptr);
    CloseHandle(f);
}

#endif
static FARPROC original(const char *name) {
    static HMODULE client = LoadLibraryExW(L"C:\\stratos-xr\\vr\\direct\\client\\ValveClient.dll",
                                          nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    FARPROC proc = client ? GetProcAddress(client, name) : nullptr;
    if (!proc) {
        sxr_log("OriginalClientUnavailable");
        RaiseFailFastException(nullptr, nullptr, 0);
    }
    return proc;
}

extern "C" __declspec(dllexport) void *CreateInterface(const char *name, int *rc) {
    static auto factory = reinterpret_cast<decltype(&CreateInterface)>(original("CreateInterface"));
    void *native = factory(name, rc);
    if (native && name && !strcmp(name, STEAMCLIENT_INTERFACE_VERSION)) {
        sxr_log("SteamClient020");
        return sxr_client(static_cast<ISteamClient *>(native));
    }
    return native;
}

static HSteamPipe browserPipe;
static HSteamUser browserUser;
static HTML_BrowserReady_t ready;
static SteamAPICallCompleted_t completed;
static bool outstanding, queued, consumed;
static ULONGLONG deliverAfter;
static SRWLOCK queueLock = SRWLOCK_INIT;
struct Locked {
    Locked() { AcquireSRWLockExclusive(&queueLock); }
    ~Locked() { ReleaseSRWLockExclusive(&queueLock); }
};

ISteamHTMLSurface *sxr_browser(HSteamUser user, HSteamPipe pipe) {
    sxr_log("HTML005");
    Locked guard;
    browserPipe = pipe;
    browserUser = user;
    return sxr_surface();
}

// Called by sxr_pump while the browser pipe is locked, after Android's ack.
void sxr_result(SteamAPICall_t call, HTML_BrowserReady_t *result) {
    ready = *result;
    completed = {call, HTML_BrowserReady_t::k_iCallback, sizeof(ready)};
    // Registration happens after CreateBrowser returns. Never publish a
    // result from a concurrent poll while its caller still holds the stack.
    queued = true;
    consumed = false;
    deliverAfter = GetTickCount64() + 180;
}
extern "C" __declspec(dllexport) bool Steam_BGetCallback(HSteamPipe pipe, CallbackMsg_t *msg, int *unused) {
    {
        Locked guard;
        if (pipe && pipe == browserPipe && msg && !outstanding) {
            if (!queued) sxr_pump();
            if (queued && GetTickCount64() >= deliverAfter) {
                queued = false;
                outstanding = true;
                *msg = {browserUser, SteamAPICallCompleted_t::k_iCallback,
                        reinterpret_cast<uint8 *>(&completed), sizeof(completed)};
                sxr_log("DispatchBrowserReady");
                return true;
            }
        }
    }
    static auto get = reinterpret_cast<decltype(&Steam_BGetCallback)>(original("Steam_BGetCallback"));
    return get(pipe, msg, unused);
}
extern "C" __declspec(dllexport) bool Steam_FreeLastCallback(HSteamPipe pipe) {
    {
        Locked guard;
        if (outstanding && pipe == browserPipe) {
            sxr_log("FreeBrowserReady");
            outstanding = false;
            return true;
        }
    }
    static auto release = reinterpret_cast<decltype(&Steam_FreeLastCallback)>(original("Steam_FreeLastCallback"));
    return release(pipe);
}
extern "C" __declspec(dllexport) bool Steam_GetAPICallResult(HSteamPipe pipe, SteamAPICall_t call,
        void *dst, int size, int id, bool *failed) {
    if (sxr_owns(call)) {
        Locked guard;
        if (consumed || pipe != browserPipe || !dst || call != completed.m_hAsyncCall ||
            size != sizeof(ready) || id != HTML_BrowserReady_t::k_iCallback) return false;
        memcpy(dst, &ready, sizeof(ready));
        if (failed) *failed = false;
        // completed is borrowed by the API until FreeLastCallback. In
        // particular its call ID must survive the result lookup.
        consumed = true;
        sxr_log("DeliveredBrowserReady");
        return true;
    }
    static auto get = reinterpret_cast<decltype(&Steam_GetAPICallResult)>(original("Steam_GetAPICallResult"));
    return get(pipe, call, dst, size, id, failed);
}
extern "C" __declspec(dllexport) void Steam_ReleaseThreadLocalMemory(int exitThread) {
    static auto release = reinterpret_cast<decltype(&Steam_ReleaseThreadLocalMemory)>(original("Steam_ReleaseThreadLocalMemory"));
    release(exitThread);
}
