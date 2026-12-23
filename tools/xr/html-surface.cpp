// Steam HTML Surface 005 lifecycle for the opt-in, offline Android WebView.
// Only the verbs and dimensions below cross the boundary. Navigation, input,
// cookies and page content are deliberately unsupported.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cstdio>
#include <cstring>
#include "steam_api.h"

extern void sxr_log(const char *literal);
extern void sxr_result(SteamAPICall_t call, HTML_BrowserReady_t *ready);

namespace {
#define WEBVIEW_ROOT L"C:\\stratos-xr\\vr\\direct\\webview."
constexpr auto enabled = WEBVIEW_ROOT L"enabled";
constexpr auto command = WEBVIEW_ROOT L"cmd";
constexpr auto ack = WEBVIEW_ROOT L"ack";
#undef WEBVIEW_ROOT

// One command mailbox and one blank WebView per container.
SRWLOCK lock = SRWLOCK_INIT;
struct Guard {
    Guard() { AcquireSRWLockExclusive(&lock); }
    ~Guard() { ReleaseSRWLockExclusive(&lock); }
};

bool initialized;
ULONGLONG lastSequence;
HHTMLBrowser nextBrowser, browser;
SteamAPICall_t pending;
uint32 width, height;

bool publish(const char *verb, uint32 w, uint32 h, ULONGLONG sequence) {
    WCHAR tmp[MAX_PATH];
    if (swprintf(tmp, MAX_PATH, L"%ls.%llu.tmp", command, sequence) < 0) return false;
    char line[96];
    int length = std::snprintf(line, sizeof(line), "%llu %s %u %u\n", sequence, verb, w, h);
    if (length <= 0 || length >= int(sizeof(line))) return false;
    HANDLE file = CreateFileW(tmp, GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return false;
    DWORD written = 0;
    bool complete = WriteFile(file, line, DWORD(length), &written, nullptr) && written == DWORD(length);
    if (CloseHandle(file) && complete && MoveFileExW(tmp, command, MOVEFILE_REPLACE_EXISTING)) return true;
    DeleteFileW(tmp);
    return false;
}

bool request(const char *verb, uint32 w = 0, uint32 h = 0, DWORD timeout = 3000) {
    if (GetFileAttributesW(enabled) == INVALID_FILE_ATTRIBUTES) return false;
    ULONGLONG sequence = (GetTickCount64() << 16) | (GetCurrentProcessId() & 0xffffu);
    if (sequence <= lastSequence) sequence = lastSequence + 1;
    lastSequence = sequence;
    if (!publish(verb, w, h, sequence)) return false;
    char ok[48], error[48];
    int okSize = std::snprintf(ok, sizeof(ok), "%llu OK\n", sequence);
    int errorSize = std::snprintf(error, sizeof(error), "%llu ERROR\n", sequence);
    ULONGLONG start = GetTickCount64();
    do {
        Sleep(25);
        HANDLE file = CreateFileW(ack, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE | FILE_SHARE_WRITE,
                                  nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE) continue;
        char reply[64];
        DWORD n = 0;
        bool read = ReadFile(file, reply, sizeof(reply), &n, nullptr);
        CloseHandle(file);
        if (!read) continue;
        if (n == DWORD(okSize) && !std::memcmp(reply, ok, n)) return true;
        if (n == DWORD(errorSize) && !std::memcmp(reply, error, n)) return false;
    } while (GetTickCount64() - start < timeout);
    return false;
}

// MSVC has one deleting-destructor entry. Deriving from the SDK interface
// using MinGW would put two destructor slots ahead of Init. This singleton
// exposes the Windows vtable to the game and Valve's flat API, in SDK order.
using Mouse = ISteamHTMLSurface::EHTMLMouseButton;
using Modifiers = ISteamHTMLSurface::EHTMLKeyModifiers;
struct WindowsSurface {
    virtual void *DeletingDestructor(unsigned) { return this; }

    virtual bool Init() {
        sxr_log("Init");
        Guard guard;
        if (!initialized) initialized = request("INIT");
        return initialized;
    }

    virtual bool Shutdown() {
        sxr_log("Shutdown");
        Guard guard;
        if (!initialized) return true;
        pending = k_uAPICallInvalid;
        browser = INVALID_HTMLBROWSER;
        initialized = false;
        return request("SHUTDOWN");
    }

    virtual SteamAPICall_t CreateBrowser(const char *, const char *) {
        sxr_log("CreateBrowser");
        Guard guard;
        if (!initialized || browser != INVALID_HTMLBROWSER) return k_uAPICallInvalid;
        // Android replies only on about:blank completion or its 10s timeout.
        if (!request("CREATE", 1, 1, 15000)) return k_uAPICallInvalid;
        width = height = 1;
        if (++nextBrowser == INVALID_HTMLBROWSER) ++nextBrowser;
        browser = nextBrowser;
        pending = 0x5358524800000000ULL | browser;
        return pending;
    }

    virtual void RemoveBrowser(HHTMLBrowser handle) {
        sxr_log("RemoveBrowser");
        Guard guard;
        if (!browser || browser != handle) return;
        pending = k_uAPICallInvalid;
        browser = INVALID_HTMLBROWSER;
        request("REMOVE");
    }

    virtual void LoadURL(HHTMLBrowser, const char *, const char *) { sxr_log("LoadURL"); }

    virtual void SetSize(HHTMLBrowser handle, uint32 w, uint32 h) {
        Guard guard;
        if (!browser || browser != handle || !w || !h || w > 8192 || h > 8192) return;
        if (width == w && height == h) return;
        sxr_log("SetSize");
        if (request("SIZE", w, h)) {
            width = w;
            height = h;
        }
    }

    virtual void StopLoad(HHTMLBrowser) {}
    virtual void Reload(HHTMLBrowser) {}
    virtual void GoBack(HHTMLBrowser) {}
    virtual void GoForward(HHTMLBrowser) {}
    virtual void AddHeader(HHTMLBrowser, const char *, const char *) {}
    virtual void ExecuteJavascript(HHTMLBrowser, const char *) {}
    virtual void MouseUp(HHTMLBrowser, Mouse) {}
    virtual void MouseDown(HHTMLBrowser, Mouse) {}
    virtual void MouseDoubleClick(HHTMLBrowser, Mouse) {}
    virtual void MouseMove(HHTMLBrowser, int, int) {}
    virtual void MouseWheel(HHTMLBrowser, int32) {}
    virtual void KeyDown(HHTMLBrowser, uint32, Modifiers, bool) {}
    virtual void KeyUp(HHTMLBrowser, uint32, Modifiers) {}
    virtual void KeyChar(HHTMLBrowser, uint32, Modifiers) {}
    virtual void SetHorizontalScroll(HHTMLBrowser, uint32) {}
    virtual void SetVerticalScroll(HHTMLBrowser, uint32) {}
    virtual void SetKeyFocus(HHTMLBrowser, bool) { sxr_log("SetKeyFocus"); }
    virtual void ViewSource(HHTMLBrowser) {}
    virtual void CopyToClipboard(HHTMLBrowser) {}
    virtual void PasteFromClipboard(HHTMLBrowser) {}
    virtual void Find(HHTMLBrowser, const char *, bool, bool) {}
    virtual void StopFind(HHTMLBrowser) {}
    virtual void GetLinkAtPosition(HHTMLBrowser, int, int) {}
    virtual void SetCookie(const char *, const char *, const char *, const char *, RTime32, bool, bool) {}
    virtual void SetPageScaleFactor(HHTMLBrowser, float, int, int) {}
    virtual void SetBackgroundMode(HHTMLBrowser, bool) {}
    virtual void SetDPIScalingFactor(HHTMLBrowser, float) {}
    virtual void OpenDeveloperTools(HHTMLBrowser) {}
    virtual void AllowStartRequest(HHTMLBrowser, bool) {}
    virtual void JSDialogResponse(HHTMLBrowser, bool) {}
    virtual void FileLoadDialogResponse(HHTMLBrowser, const char **) {}
};
WindowsSurface surface;
} // namespace

ISteamHTMLSurface *sxr_surface() {
    return reinterpret_cast<ISteamHTMLSurface *>(&surface);
}

bool sxr_owns(SteamAPICall_t call) {
    return (call >> 32) == 0x53585248u && uint32(call) != 0;
}

void sxr_pump() {
    SteamAPICall_t call;
    HTML_BrowserReady_t ready = {};
    {
        Guard guard;
        if (pending == k_uAPICallInvalid) return;
        ready.unBrowserHandle = browser;
        call = pending;
        pending = k_uAPICallInvalid;
    }
    // Callback code may resize or release the browser synchronously.
    sxr_result(call, &ready);
}
