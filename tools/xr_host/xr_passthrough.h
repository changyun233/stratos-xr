/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once

#include <stdbool.h>
#include <openxr/openxr.h>

#ifdef __cplusplus
extern "C" {
#endif

struct XrPassthroughState
{
    PFN_xrCreatePassthroughFB create;
    PFN_xrDestroyPassthroughFB destroy;
    PFN_xrPassthroughStartFB start;
    PFN_xrPassthroughPauseFB pause;
    PFN_xrCreatePassthroughLayerFB createLayer;
    PFN_xrDestroyPassthroughLayerFB destroyLayer;
    PFN_xrPassthroughLayerResumeFB resumeLayer;
    PFN_xrPassthroughLayerPauseFB pauseLayer;

    XrPassthroughFB feature;
    XrPassthroughLayerFB layer;
    bool supported;
    bool featureRunning;
    bool layerRunning;
    bool requested;
    unsigned retryFrames;
};

void XrPassthroughInit(struct XrPassthroughState *state, XrInstance instance,
                       PFN_xrGetInstanceProcAddr getProcAddr);
XrPassthroughLayerFB XrPassthroughUpdate(struct XrPassthroughState *state,
                                         XrSession session, bool requested);
void XrPassthroughSuspend(struct XrPassthroughState *state);
void XrPassthroughDestroy(struct XrPassthroughState *state);

#ifdef __cplusplus
}
#endif
