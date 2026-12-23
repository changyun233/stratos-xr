// Build the actual backend with the local windows.h fake. Invoke the concrete
// object because the native C++ SDK uses a different destructor slot layout.
#include "html-surface.cpp"

static int readyCount;
static SteamAPICall_t callId;
static std::string lastLog;
static HHTMLBrowser handle;

void sxr_log(const char *literal) { lastLog = literal; }

void sxr_result(SteamAPICall_t call, HTML_BrowserReady_t *ready) {
    assert(call == callId && sxr_owns(call));
    assert(ready->unBrowserHandle != INVALID_HTMLBROWSER);
    handle = ready->unBrowserHandle;
    ++readyCount;
    // A callback running under the mailbox lock would deadlock here.
    surface.SetSize(handle, 700, 600);
}

int main() {
    assert(sxr_surface() != nullptr);
    assert(!sxr_owns(k_uAPICallInvalid) && !sxr_owns(2));
    assert(!surface.Init() && mock::published == 0);
    mock::enabled = true;
    mock::failRename = true;
    assert(!surface.Init() && mock::temp.empty() && mock::published == 0);
    mock::failRename = false;
    assert(surface.Init() && surface.Init());
    assert(mock::command == "INIT 0 0\n" && mock::published == 1 && !mock::stale);

    mock::success = false;
    assert(surface.CreateBrowser(nullptr, nullptr) == k_uAPICallInvalid);
    sxr_pump();
    assert(readyCount == 0);
    mock::success = true;
    callId = surface.CreateBrowser(nullptr, nullptr);
    assert(callId != k_uAPICallInvalid && readyCount == 0);
    assert(mock::command == "CREATE 1 1\n");
    assert(surface.CreateBrowser(nullptr, nullptr) == k_uAPICallInvalid);
    sxr_pump();
    sxr_pump();
    assert(readyCount == 1 && mock::command == "SIZE 700 600\n");

    unsigned before = mock::published;
    surface.SetSize(handle, 700, 600);
    surface.SetSize(handle, 0, 400);
    surface.SetSize(handle, 8193, 400);
    surface.SetSize(INVALID_HTMLBROWSER, 100, 100);
    // A URL or POST read must fail loudly, even if it's only for logging.
    surface.LoadURL(handle, reinterpret_cast<const char *>(1), reinterpret_cast<const char *>(2));
    assert(lastLog == "LoadURL" && mock::published == before);

    surface.RemoveBrowser(handle);
    assert(mock::command == "REMOVE 0 0\n");
    auto second = surface.CreateBrowser(nullptr, nullptr);
    assert(second != k_uAPICallInvalid && second != callId);
    assert(surface.Shutdown() && mock::command == "SHUTDOWN 0 0\n");
    sxr_pump();
    assert(readyCount == 1);

    mock::timedOut = true;
    auto start = mock::ticks;
    assert(!surface.Init() && mock::ticks - start >= 3000);
    assert(mock::command == "INIT 0 0\n");
    std::puts("HTML Surface offline lifecycle passed");
}
