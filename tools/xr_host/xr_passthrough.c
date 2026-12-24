/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "xr_passthrough.h"

#ifdef __ANDROID__
#include <android/log.h>
#else
#include <stdio.h>
#endif

static bool succeeded(const char *operation, XrResult result)
{
    if (XR_FAILED(result)) {
#ifdef __ANDROID__
        __android_log_print(ANDROID_LOG_WARN, "StratosXR", "%s failed (%d)", operation, (int)result);
#else
        fprintf(stderr, "%s failed (%d)\n", operation, (int)result);
#endif
    }
    return XR_SUCCEEDED(result);
}

#define CHECK(call) succeeded(#call, (call))

void XrPassthroughInit(struct XrPassthroughState *state, XrInstance instance,
                       PFN_xrGetInstanceProcAddr getProcAddr)
{
    *state = (struct XrPassthroughState){0};
#define LOAD(member, command) \
    PFN_xrVoidFunction member = NULL; \
    if (!CHECK(getProcAddr(instance, #command, &member)) || !member) return; \
    state->member = (PFN_##command)member;
    LOAD(create, xrCreatePassthroughFB)
    LOAD(destroy, xrDestroyPassthroughFB)
    LOAD(start, xrPassthroughStartFB)
    LOAD(pause, xrPassthroughPauseFB)
    LOAD(createLayer, xrCreatePassthroughLayerFB)
    LOAD(destroyLayer, xrDestroyPassthroughLayerFB)
    LOAD(resumeLayer, xrPassthroughLayerResumeFB)
    LOAD(pauseLayer, xrPassthroughLayerPauseFB)
#undef LOAD
    state->supported = true;
}

static bool pausePassthrough(struct XrPassthroughState *state)
{
    if (!state->featureRunning)
        return true;

    if (state->layerRunning && CHECK(state->pauseLayer(state->layer)))
        state->layerRunning = false;

    // Feature pause stops all composition even if the layer-level pause failed.
    if (CHECK(state->pause(state->feature))) {
        state->featureRunning = false;
#ifdef __ANDROID__
        __android_log_print(ANDROID_LOG_INFO, "StratosXR", "Application passthrough paused");
#endif
    }
    return !state->featureRunning;
}

static bool resumePassthrough(struct XrPassthroughState *state, XrSession session)
{
    if (state->feature == XR_NULL_HANDLE) {
        XrPassthroughCreateInfoFB info = {.type = XR_TYPE_PASSTHROUGH_CREATE_INFO_FB};
        XrPassthroughFB feature = XR_NULL_HANDLE;
        if (!CHECK(state->create(session, &info, &feature)))
            return false;
        state->feature = feature;
    }
    if (state->layer == XR_NULL_HANDLE) {
        XrPassthroughLayerCreateInfoFB info = {
            .type = XR_TYPE_PASSTHROUGH_LAYER_CREATE_INFO_FB,
            .passthrough = state->feature,
            .purpose = XR_PASSTHROUGH_LAYER_PURPOSE_RECONSTRUCTION_FB,
        };
        XrPassthroughLayerFB layer = XR_NULL_HANDLE;
        if (!CHECK(state->createLayer(session, &info, &layer)))
            return false;
        state->layer = layer;
    }
    if (!state->featureRunning) {
        if (!CHECK(state->start(state->feature)))
            return false;
        state->featureRunning = true;
    }
    if (!state->layerRunning) {
        if (!CHECK(state->resumeLayer(state->layer))) {
            pausePassthrough(state);
            return false;
        }
        state->layerRunning = true;
#ifdef __ANDROID__
        __android_log_print(ANDROID_LOG_INFO, "StratosXR", "Application passthrough resumed");
#endif
    }
    return true;
}

XrPassthroughLayerFB XrPassthroughUpdate(struct XrPassthroughState *state,
                                         XrSession session, bool requested)
{
    if (!state->supported)
        return XR_NULL_HANDLE;

    if (state->requested != requested) {
        state->requested = requested;
        state->retryFrames = 0;
    }
    if (state->retryFrames) {
        state->retryFrames--;
        return XR_NULL_HANDLE;
    }

    bool success = requested ? resumePassthrough(state, session) : pausePassthrough(state);
    if (!success)
        state->retryFrames = 60;
    return success && requested ? state->layer : XR_NULL_HANDLE;
}

void XrPassthroughSuspend(struct XrPassthroughState *state)
{
    pausePassthrough(state);
    state->requested = false;
    state->retryFrames = 0;
}

void XrPassthroughDestroy(struct XrPassthroughState *state)
{
    XrPassthroughSuspend(state);
    if (state->layer != XR_NULL_HANDLE)
        CHECK(state->destroyLayer(state->layer));
    if (state->feature != XR_NULL_HANDLE)
        CHECK(state->destroy(state->feature));
    *state = (struct XrPassthroughState){0};
}
