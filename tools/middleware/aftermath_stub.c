/*
 * aftermath_stub.c — Safe native ARM64EC no-op stub for GFSDK_Aftermath_Lib.x64.dll.
 * NVIDIA Aftermath crash telemetry is unsupported on Qualcomm Adreno / Turnip.
 * Returns GFSDK_Aftermath_Result_FAIL_FeatureUnsupported (0xBAD00001) on init
 * queries so the game cleanly skips GPU breadcrumb / crash-dump registration.
 */
#include <stdint.h>

#define AFTERMATH_UNSUPPORTED ((uint32_t)0xBAD00001u)

uint32_t GFSDK_Aftermath_EnableGpuCrashDumps(uint32_t apiVersion, uint32_t watchedApis,
    uint32_t flags, void *cb1, void *cb2, void *cb3, void *cb4, void *userData) {
    (void)apiVersion; (void)watchedApis; (void)flags;
    (void)cb1; (void)cb2; (void)cb3; (void)cb4; (void)userData;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_DisableGpuCrashDumps(void) { return AFTERMATH_UNSUPPORTED; }
uint32_t GFSDK_Aftermath_DX12_Initialize(uint32_t version, uint32_t flags, void *device) {
    (void)version; (void)flags; (void)device;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_DX12_CreateContextHandle(void *cmdList, void **outCtx) {
    (void)cmdList;
    if (outCtx) *outCtx = 0;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_ReleaseContextHandle(void *ctx) {
    (void)ctx;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_SetEventMarker(void *ctx, const void *data, uint32_t size) {
    (void)ctx; (void)data; (void)size;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_GetData(uint32_t numCtx, void *const *ctxs, void *outData) {
    (void)numCtx; (void)ctxs; (void)outData;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_GetDeviceStatus(void *outStatus) {
    if (outStatus) *(uint32_t *)outStatus = 0; /* Unknown / Disabled */
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_GetPageFaultInformation(void *outInfo) {
    (void)outInfo;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_GetCrashDumpStatus(void *outStatus) {
    if (outStatus) *(uint32_t *)outStatus = 0;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_GpuCrashDump_CreateDecoder(uint32_t apiVersion, const void *dump, uint32_t size, void **out) {
    (void)apiVersion; (void)dump; (void)size;
    if (out) *out = 0;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_GpuCrashDump_DestroyDecoder(void *decoder) {
    (void)decoder;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_DX12_RegisterResource(void *resource, void **outResourceHandle) {
    (void)resource;
    if (outResourceHandle) *outResourceHandle = 0;
    return AFTERMATH_UNSUPPORTED;
}
uint32_t GFSDK_Aftermath_DX12_UnregisterResource(void *resourceHandle) {
    (void)resourceHandle;
    return AFTERMATH_UNSUPPORTED;
}
