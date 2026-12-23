// Diagnostic for a running lightweight client. Use a separate unnumbered pipe,
// never initialize the game's Steam API, navigate to a URL, or read sign-in data.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <cstdio>
#include "steam_api.h"
#include <initializer_list>
using HtmlMethod = bool (__cdecl *)(ISteamHTMLSurface *);

static void record(const char *name, bool ok) {
    std::printf("%s=%d\n", name, int(ok));
    std::fflush(stdout);
}

int main() {
    if (!std::freopen("C:\\stratos-xr\\vr\\direct\\html-probe.txt", "w", stdout)) return 1;
    for (auto key : {"SteamAppId", "SteamGameId", "SteamOverlayGameId"}) {
        char value[32] = {};
        DWORD size = GetEnvironmentVariableA(key, value, sizeof(value));
        if (size && (size >= sizeof(value) || lstrcmpA(value, "0"))) {
            record("unnumbered", false);
            return 2;
        }
    }
    record("unnumbered", true);
    if (GetEnvironmentVariableA("WINE_OPEN_WITH_ANDROID_BROWSER", nullptr, 0))
        record("shell_open_probe", (INT_PTR)ShellExecuteW(nullptr, L"open",
               L"https://stratos-browser-probe.invalid/", nullptr, nullptr, SW_HIDE) > 32);
    const auto path = L"C:\\Program Files (x86)\\Steam";
    if (!SetDllDirectoryW(path)) return 3;
    HMODULE lib = LoadLibraryW(L"C:\\Program Files (x86)\\Steam\\steamclient64.dll");
    HMODULE flat = LoadLibraryW(L"C:\\stratos-xr\\MSFS2024\\steam_api64.dll");
    record("libraries", lib && flat);
    if (!lib || !flat) return 4;
    using Factory = void *(__cdecl *)(const char *, int *);
    auto factory = reinterpret_cast<Factory>(GetProcAddress(lib, "CreateInterface"));
    auto init = reinterpret_cast<HtmlMethod>(
        GetProcAddress(flat, "SteamAPI_ISteamHTMLSurface_Init"));
    auto shutdown = reinterpret_cast<HtmlMethod>(
        GetProcAddress(flat, "SteamAPI_ISteamHTMLSurface_Shutdown"));
    if (!factory || !init || !shutdown) return 5;
    int rc = 0;
    auto client = static_cast<ISteamClient *>(factory(STEAMCLIENT_INTERFACE_VERSION, &rc));
    record("client021", client != nullptr);
    if (!client) return 6;
    auto pipe = client->CreateSteamPipe();
    record("pipe", pipe != 0);
    if (!pipe) return 7;
    auto user = client->ConnectToGlobalUser(pipe);
    record("global_user", user != 0);
    if (user) {
        auto html = client->GetISteamHTMLSurface(user, pipe, STEAMHTMLSURFACE_INTERFACE_VERSION);
        record("html005", html != nullptr);
        if (html) {
            bool ready = init(html);
            record("html_init", ready);
            if (ready) record("html_shutdown", shutdown(html));
        }
        client->ReleaseUser(pipe, user);
    }
    record("release_pipe", client->BReleaseSteamPipe(pipe));
    return 0;
}
