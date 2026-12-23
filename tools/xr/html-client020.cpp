// SDK 1.56 declares SteamClient020. Keep its private slots callable so every
// operation other than an available HTML Surface 005 delegates to the client.
#define STEAM_API_NODLL
#include "steam_api.h"
#include <cstring>
#include <map>
#include <mutex>
#include <string_view>

extern ISteamHTMLSurface *sxr_browser(HSteamUser user, HSteamPipe pipe);

namespace {
static_assert(std::string_view(STEAMCLIENT_INTERFACE_VERSION) == "SteamClient020");
static_assert(std::string_view(STEAMHTMLSURFACE_INTERFACE_VERSION) == "STEAMHTMLSURFACE_INTERFACE_VERSION_005");

class Client020 final : public ISteamClient {
    ISteamClient *const native;

    template <typename T>
    static T *surface(T *original, HSteamUser user, HSteamPipe pipe, const char *version) {
        if (!original || !version || std::strcmp(version, STEAMHTMLSURFACE_INTERFACE_VERSION))
            return original;
        return sxr_browser(user, pipe);
    }

public:
    explicit Client020(ISteamClient *client) : native(client) {}

    HSteamPipe CreateSteamPipe() override { return native->CreateSteamPipe(); }
    bool BReleaseSteamPipe(HSteamPipe pipe) override { return native->BReleaseSteamPipe(pipe); }
    HSteamUser ConnectToGlobalUser(HSteamPipe pipe) override { return native->ConnectToGlobalUser(pipe); }
    HSteamUser CreateLocalUser(HSteamPipe *pipe, EAccountType type) override {
        return native->CreateLocalUser(pipe, type);
    }
    void ReleaseUser(HSteamPipe pipe, HSteamUser user) override { native->ReleaseUser(pipe, user); }
    void SetLocalIPBinding(const SteamIPAddress_t &ip, uint16 port) override {
        native->SetLocalIPBinding(ip, port);
    }

    void *GetISteamGenericInterface(HSteamUser user, HSteamPipe pipe, const char *version) override {
        return surface(native->GetISteamGenericInterface(user, pipe, version), user, pipe, version);
    }
    ISteamHTMLSurface *GetISteamHTMLSurface(HSteamUser user, HSteamPipe pipe, const char *version) override {
        return surface(native->GetISteamHTMLSurface(user, pipe, version), user, pipe, version);
    }

    ISteamUtils *GetISteamUtils(HSteamPipe pipe, const char *version) override {
        return native->GetISteamUtils(pipe, version);
    }
#define FORWARD_GETTER(type) \
    type *Get##type(HSteamUser user, HSteamPipe pipe, const char *version) override { \
        return native->Get##type(user, pipe, version); \
    }
    FORWARD_GETTER(ISteamUser)
    FORWARD_GETTER(ISteamGameServer)
    FORWARD_GETTER(ISteamFriends)
    FORWARD_GETTER(ISteamMatchmaking)
    FORWARD_GETTER(ISteamMatchmakingServers)
    FORWARD_GETTER(ISteamUserStats)
    FORWARD_GETTER(ISteamGameServerStats)
    FORWARD_GETTER(ISteamApps)
    FORWARD_GETTER(ISteamNetworking)
    FORWARD_GETTER(ISteamRemoteStorage)
    FORWARD_GETTER(ISteamScreenshots)
    FORWARD_GETTER(ISteamGameSearch)
    FORWARD_GETTER(ISteamHTTP)
    FORWARD_GETTER(ISteamController)
    FORWARD_GETTER(ISteamUGC)
    FORWARD_GETTER(ISteamAppList)
    FORWARD_GETTER(ISteamMusic)
    FORWARD_GETTER(ISteamMusicRemote)
    FORWARD_GETTER(ISteamInventory)
    FORWARD_GETTER(ISteamVideo)
    FORWARD_GETTER(ISteamParentalSettings)
    FORWARD_GETTER(ISteamInput)
    FORWARD_GETTER(ISteamParties)
    FORWARD_GETTER(ISteamRemotePlay)
#undef FORWARD_GETTER

    void RunFrame() override { native->RunFrame(); }
    uint32 GetIPCCallCount() override { return native->GetIPCCallCount(); }
    void SetWarningMessageHook(SteamAPIWarningMessageHook_t hook) override {
        native->SetWarningMessageHook(hook);
    }
    bool BShutdownIfAllPipesClosed() override { return native->BShutdownIfAllPipesClosed(); }
    void *DEPRECATED_GetISteamUnifiedMessages(HSteamUser user, HSteamPipe pipe, const char *version) override {
        return native->DEPRECATED_GetISteamUnifiedMessages(user, pipe, version);
    }
    void DEPRECATED_Set_SteamAPI_CPostAPIResultInProcess(void (*callback)()) override {
        native->DEPRECATED_Set_SteamAPI_CPostAPIResultInProcess(callback);
    }
    void DEPRECATED_Remove_SteamAPI_CPostAPIResultInProcess(void (*callback)()) override {
        native->DEPRECATED_Remove_SteamAPI_CPostAPIResultInProcess(callback);
    }
    void Set_SteamAPI_CCheckCallbackRegisteredInProcess(SteamAPI_CheckCallbackRegistered_t callback) override {
        native->Set_SteamAPI_CCheckCallbackRegisteredInProcess(callback);
    }
    void DestroyAllInterfaces() override { native->DestroyAllInterfaces(); }
};
} // namespace

ISteamClient *sxr_client(ISteamClient *native) {
    if (!native) return nullptr;
    // The SDK retains ownership of its objects. Preserve stable pointer identity
    // across repeated factory calls without rebinding previously returned clients.
    static std::mutex lock;
    static std::map<ISteamClient *, Client020> clients;
    std::lock_guard<std::mutex> guard(lock);
    return &clients.try_emplace(native, native).first->second;
}
