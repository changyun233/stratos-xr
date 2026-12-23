// Dispatch the real browser result through the SteamClient020 callback API.
// All other calls would require the original client and must stay unreachable.
#include "windows.h"
#define __declspec(x)
using HMODULE = void *;
using FARPROC = void (*)();
constexpr int LOAD_WITH_ALTERED_SEARCH_PATH = 8;
static HMODULE LoadLibraryExW(const WCHAR *, void *, int) { std::abort(); }
static FARPROC GetProcAddress(HMODULE, const char *) { std::abort(); }
static void RaiseFailFastException(void *, void *, int) { std::abort(); }
#define SXR_TEST_CLIENT
#include "html-client.cpp"
#include "html-surface.cpp"
void sxr_log(const char *) {}
ISteamClient *sxr_client(ISteamClient *) { std::abort(); }

int main() {
    mock::enabled = true;
    assert(sxr_browser(5, 7) == sxr_surface());
    assert(surface.Init());
    auto call = surface.CreateBrowser(nullptr, nullptr);
    assert(sxr_owns(call));
    // A concurrent poll starts the delayed publication timer.
    {
        Locked guard;
        sxr_pump();
    }
    assert(queued && !outstanding);
    Sleep(200);
    CallbackMsg_t msg{};
    assert(Steam_BGetCallback(7, &msg, nullptr));
    assert(msg.m_iCallback == SteamAPICallCompleted_t::k_iCallback);
    auto *payload = reinterpret_cast<SteamAPICallCompleted_t *>(msg.m_pubParam);
    assert(payload->m_hAsyncCall == call && msg.m_hSteamUser == 5);
    HTML_BrowserReady_t out{};
    bool failed = true;
    assert(!Steam_GetAPICallResult(8, call, &out, sizeof(out), payload->m_iCallback, &failed));
    assert(Steam_GetAPICallResult(7, call, &out, sizeof(out), payload->m_iCallback, &failed));
    assert(out.unBrowserHandle && !failed);
    assert(payload->m_hAsyncCall == call);
    assert(Steam_FreeLastCallback(7));
    assert(!outstanding);
    surface.RemoveBrowser(out.unBrowserHandle);
    assert(surface.Shutdown());
    puts("Browser event lifetime passed");
}
