/*
 * tobii_stub.c — Safe native ARM64EC no-op stub for tobii_gameintegration_x64.dll.
 * Standalone PICO Space Pro eye tracking runs via OpenXR XR_EXT_eye_gaze_interaction,
 * never via desktop Tobii USB hardware.
 */
#include <stdint.h>

void *GetApi(const char *appName) {
    (void)appName;
    return 0;
}

void *GetApiObject(const char *appName) {
    (void)appName;
    return 0;
}

int32_t TobiiShutdown(void) {
    return 0;
}

int32_t tobii_api_create(void **api, void *customLog, void *customAlloc) {
    (void)customLog; (void)customAlloc;
    if (api) *api = 0;
    return 1; /* TOBII_ERROR_INTERNAL / unavailable */
}

int32_t tobii_api_destroy(void *api) {
    (void)api;
    return 0;
}
