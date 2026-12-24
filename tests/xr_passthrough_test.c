/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "xr_passthrough.h"

#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define SESSION ((XrSession)(uintptr_t)1)
#define FEATURE ((XrPassthroughFB)(uintptr_t)2)
#define LAYER ((XrPassthroughLayerFB)(uintptr_t)3)

static char calls[64];
static size_t callCount;
static char failOp;
static bool featureExists;
static bool layerExists;
static bool featureRunning;
static bool layerRunning;

static bool record(char op)
{
    assert(callCount < sizeof(calls) - 1);
    calls[callCount++] = op;
    if (failOp != op)
        return true;
    failOp = 0;
    return false;
}

static void expect(const char *expected)
{
    assert(strcmp(calls, expected) == 0);
    memset(calls, 0, sizeof(calls));
    callCount = 0;
}

static XrResult XRAPI_CALL create(XrSession session, const XrPassthroughCreateInfoFB *info,
                                  XrPassthroughFB *handle)
{
    assert(session == SESSION && !featureExists);
    assert(info->type == XR_TYPE_PASSTHROUGH_CREATE_INFO_FB && !info->flags);
    *handle = FEATURE; // Even a failed call may have written to the output.
    if (!record('c')) return XR_ERROR_RUNTIME_FAILURE;
    featureExists = true;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL createLayer(XrSession session, const XrPassthroughLayerCreateInfoFB *info,
                                       XrPassthroughLayerFB *handle)
{
    assert(session == SESSION && featureExists && !layerExists);
    assert(info->passthrough == FEATURE && !info->flags);
    assert(info->type == XR_TYPE_PASSTHROUGH_LAYER_CREATE_INFO_FB);
    assert(info->purpose == XR_PASSTHROUGH_LAYER_PURPOSE_RECONSTRUCTION_FB);
    *handle = LAYER;
    if (!record('l')) return XR_ERROR_RUNTIME_FAILURE;
    layerExists = true;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL start(XrPassthroughFB handle)
{
    assert(handle == FEATURE && featureExists && !featureRunning);
    if (!record('s')) return XR_ERROR_RUNTIME_FAILURE;
    featureRunning = true;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL resumeLayer(XrPassthroughLayerFB handle)
{
    assert(handle == LAYER && layerExists && !layerRunning && featureRunning);
    if (!record('r')) return XR_ERROR_RUNTIME_FAILURE;
    layerRunning = true;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL pauseLayer(XrPassthroughLayerFB handle)
{
    assert(handle == LAYER && layerExists && layerRunning && featureRunning);
    if (!record('p')) return XR_ERROR_RUNTIME_FAILURE;
    layerRunning = false;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL pauseFeature(XrPassthroughFB handle)
{
    assert(handle == FEATURE && featureExists && featureRunning);
    if (!record('f')) return XR_ERROR_RUNTIME_FAILURE;
    featureRunning = false;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL destroyLayer(XrPassthroughLayerFB handle)
{
    assert(handle == LAYER && layerExists);
    record('x');
    layerExists = false;
    layerRunning = false;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL destroy(XrPassthroughFB handle)
{
    assert(handle == FEATURE && featureExists && !layerExists);
    record('d');
    featureExists = false;
    featureRunning = false;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL resolve(XrInstance instance, const char *name, PFN_xrVoidFunction *func)
{
    (void)instance;
#define RESOLVE(command, impl) \
    if (!strcmp(name, #command)) { *func = (PFN_xrVoidFunction)impl; return XR_SUCCESS; }
    RESOLVE(xrCreatePassthroughFB, create)
    RESOLVE(xrCreatePassthroughLayerFB, createLayer)
    RESOLVE(xrPassthroughStartFB, start)
    RESOLVE(xrPassthroughLayerResumeFB, resumeLayer)
    RESOLVE(xrPassthroughLayerPauseFB, pauseLayer)
    RESOLVE(xrPassthroughPauseFB, pauseFeature)
    RESOLVE(xrDestroyPassthroughLayerFB, destroyLayer)
    RESOLVE(xrDestroyPassthroughFB, destroy)
#undef RESOLVE
    return XR_ERROR_FUNCTION_UNSUPPORTED;
}

static XrResult XRAPI_CALL resolveIncomplete(XrInstance instance, const char *name,
                                              PFN_xrVoidFunction *func)
{
    if (!strcmp(name, "xrPassthroughLayerPauseFB"))
        return XR_ERROR_FUNCTION_UNSUPPORTED;
    return resolve(instance, name, func);
}

static void lifecycle(void)
{
    struct XrPassthroughState state = {0};
    assert(!XrPassthroughUpdate(&state, SESSION, true));
    XrPassthroughInit(&state, XR_NULL_HANDLE, resolveIncomplete);
    assert(!XrPassthroughUpdate(&state, SESSION, true));
    XrPassthroughDestroy(&state);
    expect("");

    XrPassthroughInit(&state, XR_NULL_HANDLE, resolve);
    assert(!XrPassthroughUpdate(&state, SESSION, false));
    expect("");
    assert(XrPassthroughUpdate(&state, SESSION, true) == LAYER);
    assert(XrPassthroughUpdate(&state, SESSION, true) == LAYER);
    expect("clsr");
    assert(!XrPassthroughUpdate(&state, SESSION, false));
    assert(!XrPassthroughUpdate(&state, SESSION, false));
    expect("pf");
    assert(XrPassthroughUpdate(&state, SESSION, true) == LAYER);
    XrPassthroughSuspend(&state);
    XrPassthroughSuspend(&state);
    expect("srpf");
    assert(XrPassthroughUpdate(&state, SESSION, true) == LAYER);
    XrPassthroughDestroy(&state);
    XrPassthroughDestroy(&state);
    expect("srpfxd");
}

static void failureRecovery(void)
{
    struct XrPassthroughState state;
    XrPassthroughInit(&state, XR_NULL_HANDLE, resolve);
    failOp = 'c';
    assert(!XrPassthroughUpdate(&state, SESSION, true));
    assert(!XrPassthroughUpdate(&state, SESSION, true));
    expect("c");
    assert(!XrPassthroughUpdate(&state, SESSION, false));
    failOp = 'l';
    assert(!XrPassthroughUpdate(&state, SESSION, true));
    expect("cl");
    XrPassthroughSuspend(&state);
    failOp = 's';
    assert(!XrPassthroughUpdate(&state, SESSION, true));
    expect("ls");
    XrPassthroughSuspend(&state);
    failOp = 'r';
    assert(!XrPassthroughUpdate(&state, SESSION, true));
    assert(!featureRunning);
    expect("srf");
    for (int i = 0; i < 60; ++i)
        assert(!XrPassthroughUpdate(&state, SESSION, true));
    assert(XrPassthroughUpdate(&state, SESSION, true) == LAYER);
    expect("sr");

    failOp = 'p';
    assert(!XrPassthroughUpdate(&state, SESSION, false));
    expect("pf");
    assert(XrPassthroughUpdate(&state, SESSION, true) == LAYER);
    expect("s");

    failOp = 'f';
    assert(!XrPassthroughUpdate(&state, SESSION, false));
    assert(featureRunning && !layerRunning);
    assert(!XrPassthroughUpdate(&state, SESSION, false));
    expect("pf");
    XrPassthroughSuspend(&state);
    assert(!featureRunning);
    XrPassthroughDestroy(&state);
    expect("fxd");

    XrPassthroughInit(&state, XR_NULL_HANDLE, resolve);
    failOp = 'l';
    assert(!XrPassthroughUpdate(&state, SESSION, true));
    XrPassthroughDestroy(&state);
    expect("cld");
}

int main(void)
{
    lifecycle();
    failureRecovery();
    puts("Passthrough lifecycle and failure recovery passed");
    return 0;
}
