/*
 * stratos_xr_pe.c — StratosXR Zero-Copy OpenXR 1.0/1.1 Runtime (PE Half: stratos_xr.dll)
 *
 * Advertises:
 *   - XR_KHR_D3D12_enable
 *   - XR_VARJO_quad_views (4-view: 2x 960x888 peripheral + 2x 1440x1440 gaze foveal)
 *   - XR_EXT_eye_gaze_interaction (10ms Luna gaze via lock-free seqlock shm)
 *   - XR_KHR_composition_layer_depth (nearZ/farZ/minDepth/maxDepth for Pampas PTW)
 *   - XR_KHR_win32_convert_performance_counter_time
 *
 * Performs real vkd3d-proton D3D12 interop via ID3D12DeviceExt1 +
 * ID3D12DXVKInteropDevice (GetVulkanHandles, GetVulkanQueueInfoEx,
 * CreateResourceFromBorrowedHandle, LockCommandQueue/UnlockCommandQueue) and
 * forwards AHB allocation, Turnip VkImage import, @winlatorxr.direct
 * WXR_DIRECT_V3 messaging, gaze seqlock reads, and SYNC_FD sync to stratos_xr.so
 * via Wine's __wine_unix_call_dispatcher (MemoryWineUnixFuncs).
 */

#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef STRATOS_XR_HOST_TEST
#define XRAPI_CALL
#define XRAPI_PTR
#define SXR_EXPORT
#else
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_4.h>
#define XRAPI_CALL __stdcall
#define XRAPI_PTR  __stdcall
#define SXR_EXPORT __declspec(dllexport)
#endif

#include "stratos_xr_bridge.h"

/* Minimal exact OpenXR 1.0/1.1 ABI types & constants (verified against OpenXR-SDK) */
typedef int32_t  XrResult;
typedef uint64_t XrFlags64;
typedef uint32_t XrBool32;
typedef int64_t  XrTime;
typedef int64_t  XrDuration;
typedef uint64_t XrVersion;
typedef uint64_t XrInstance;
typedef uint64_t XrSystemId;
typedef uint64_t XrSession;
typedef uint64_t XrSpace;
typedef uint64_t XrSwapchain;
typedef uint64_t XrActionSet;
typedef uint64_t XrAction;
typedef uint64_t XrPath;
typedef int32_t  XrStructureType;
typedef int32_t  XrViewConfigurationType;
typedef int32_t  XrReferenceSpaceType;
typedef int32_t  XrSessionState;
typedef int32_t  XrEnvironmentBlendMode;
typedef int32_t  XrActionType;

#define XR_NULL_HANDLE 0ULL
#define XR_NULL_PATH   0ULL
#define XR_TRUE  1u
#define XR_FALSE 0u

#define XR_SUCCESS                                   0
#define XR_TIMEOUT_EXPIRED                           1
#define XR_EVENT_UNAVAILABLE                         4
#define XR_ERROR_VALIDATION_FAILURE                 -1
#define XR_ERROR_RUNTIME_FAILURE                    -2
#define XR_ERROR_OUT_OF_MEMORY                      -3
#define XR_ERROR_FUNCTION_UNSUPPORTED               -7
#define XR_ERROR_EXTENSION_NOT_PRESENT              -9
#define XR_ERROR_SIZE_INSUFFICIENT                  -11
#define XR_ERROR_HANDLE_INVALID                     -12
#define XR_ERROR_GRAPHICS_DEVICE_INVALID             -38
#define XR_ERROR_REFERENCE_SPACE_UNSUPPORTED         -31
#define XR_ERROR_SWAPCHAIN_FORMAT_UNSUPPORTED        -26
#define XR_ERROR_PATH_UNSUPPORTED                    -22
#define XR_ERROR_FEATURE_UNSUPPORTED                  -8
#define XR_SPACE_BOUNDS_UNAVAILABLE                    7
#define XR_REFERENCE_SPACE_TYPE_VIEW                   1
#define XR_REFERENCE_SPACE_TYPE_LOCAL                  2
#define XR_REFERENCE_SPACE_TYPE_STAGE                  3
#define SXR_SPACE_TYPE_EYE_GAZE                        4
#define XR_ACTION_TYPE_POSE_INPUT                      4
#define XR_ERROR_PATH_INVALID                       -18
#define XR_ERROR_VIEW_CONFIGURATION_TYPE_UNSUPPORTED -41
#define XR_ERROR_ENVIRONMENT_BLEND_MODE_UNSUPPORTED -42

#define XR_MAKE_VERSION(maj, min, pat) \
    ((((uint64_t)(maj) & 0xffffULL) << 48) | (((uint64_t)(min) & 0xffffULL) << 32) | ((uint64_t)(pat) & 0xffffffffULL))

#define XR_TYPE_API_LAYER_PROPERTIES                  1
#define XR_TYPE_EXTENSION_PROPERTIES                  2
#define XR_TYPE_INSTANCE_CREATE_INFO                  3
#define XR_TYPE_SYSTEM_GET_INFO                       4
#define XR_TYPE_SYSTEM_PROPERTIES                     5
#define XR_TYPE_VIEW_LOCATE_INFO                      6
#define XR_TYPE_VIEW                                  7
#define XR_TYPE_SESSION_CREATE_INFO                   8
#define XR_TYPE_SWAPCHAIN_CREATE_INFO                 9
#define XR_TYPE_SESSION_BEGIN_INFO                    10
#define XR_TYPE_VIEW_STATE                            11
#define XR_TYPE_FRAME_END_INFO                        12
#define XR_TYPE_EVENT_DATA_SESSION_STATE_CHANGED      18
#define XR_TYPE_ACTION_SET_CREATE_INFO                28
#define XR_TYPE_ACTION_CREATE_INFO                    29
#define XR_TYPE_INSTANCE_PROPERTIES                   32
#define XR_TYPE_COMPOSITION_LAYER_PROJECTION          35
#define XR_TYPE_COMPOSITION_LAYER_QUAD                36
#define XR_TYPE_REFERENCE_SPACE_CREATE_INFO           37
#define XR_TYPE_ACTION_SPACE_CREATE_INFO              38
#define XR_TYPE_VIEW_CONFIGURATION_VIEW               41
#define XR_TYPE_SPACE_LOCATION                        42
#define XR_TYPE_FRAME_STATE                           44
#define XR_TYPE_VIEW_CONFIGURATION_PROPERTIES         45
#define XR_TYPE_COMPOSITION_LAYER_PROJECTION_VIEW     48
#define XR_TYPE_INTERACTION_PROFILE_STATE             53
#define XR_TYPE_ACTION_STATE_BOOLEAN                  23
#define XR_TYPE_ACTION_STATE_FLOAT                    24
#define XR_TYPE_ACTION_STATE_VECTOR2F                 25
#define XR_TYPE_ACTION_STATE_POSE                     27
#define XR_TYPE_COMPOSITION_LAYER_DEPTH_INFO_KHR      1000010000
#define XR_TYPE_GRAPHICS_BINDING_D3D12_KHR            1000028000
#define XR_TYPE_SWAPCHAIN_IMAGE_D3D12_KHR             1000028001
#define XR_TYPE_GRAPHICS_REQUIREMENTS_D3D12_KHR       1000028002
#define XR_TYPE_SYSTEM_EYE_GAZE_INTERACTION_PROPERTIES_EXT 1000030000
#define XR_TYPE_EYE_GAZE_SAMPLE_TIME_EXT              1000030001
#define XR_TYPE_INTERACTION_PROFILE_SUGGESTED_BINDING 51
#define XR_TYPE_ACTION_STATE_GET_INFO                 43

#define XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO     2
#define XR_VIEW_CONFIGURATION_TYPE_PRIMARY_QUAD_VARJO 1000037000
#define XR_ENVIRONMENT_BLEND_MODE_OPAQUE              1

#define XR_VIEW_STATE_ORIENTATION_VALID_BIT   (1ULL << 0)
#define XR_VIEW_STATE_POSITION_VALID_BIT      (1ULL << 1)
#define XR_VIEW_STATE_ORIENTATION_TRACKED_BIT (1ULL << 2)
#define XR_VIEW_STATE_POSITION_TRACKED_BIT    (1ULL << 3)

#define XR_SPACE_LOCATION_ORIENTATION_VALID_BIT   (1ULL << 0)
#define XR_SPACE_LOCATION_POSITION_VALID_BIT      (1ULL << 1)
#define XR_SPACE_LOCATION_ORIENTATION_TRACKED_BIT (1ULL << 2)
#define XR_SPACE_LOCATION_POSITION_TRACKED_BIT    (1ULL << 3)

#define XR_SESSION_STATE_IDLE         1
#define XR_SESSION_STATE_READY        2
#define XR_SESSION_STATE_SYNCHRONIZED 3
#define XR_SESSION_STATE_VISIBLE      4
#define XR_SESSION_STATE_FOCUSED      5
#define XR_SESSION_STATE_STOPPING     6
#define XR_SESSION_STATE_EXITING      8

#define XR_CURRENT_LOADER_RUNTIME_VERSION 1u
#define XR_MAX_EXTENSION_NAME_SIZE        128
#define XR_MAX_API_LAYER_NAME_SIZE        256
#define XR_MAX_API_LAYER_DESCRIPTION_SIZE 256
#define XR_MAX_SYSTEM_NAME_SIZE           256
#define XR_MAX_RUNTIME_NAME_SIZE          128
#define XR_MAX_RESULT_STRING_SIZE         64
#define XR_MAX_STRUCTURE_NAME_SIZE        64
#define XR_MAX_PATH_LENGTH                256

#define XR_SWAPCHAIN_USAGE_SAMPLED_BIT            (1ULL << 5)
#define XR_SWAPCHAIN_USAGE_UNORDERED_ACCESS_BIT   (1ULL << 2)

#define DXGI_FORMAT_D32_FLOAT_S8X24_UINT 20
#define DXGI_FORMAT_R8G8B8A8_UNORM       28
#define DXGI_FORMAT_R8G8B8A8_UNORM_SRGB  29
#define DXGI_FORMAT_D32_FLOAT            40
#define DXGI_FORMAT_D24_UNORM_S8_UINT    45
#define DXGI_FORMAT_D16_UNORM            55
#define DXGI_FORMAT_B8G8R8A8_UNORM       87
#define DXGI_FORMAT_B8G8R8A8_UNORM_SRGB  91

#define SXR_MAX_SWAPCHAINS  16
#define SXR_MAX_SPACES      64
#define SXR_MAX_PATHS       128
#define SXR_MAX_ACTIONS     128
#define SXR_MAX_EVENTS      16
#define SXR_FRAME_PERIOD_NS 13888889LL /* 72 Hz */
#define SXR_MAX_FOV_RAD     0.6108652382f /* 35.0 deg */
#define SXR_PERIPH_HALF_H   0.8377580410f /* ~48 deg */
#define SXR_PERIPH_HALF_V   0.7679448709f /* ~44 deg */
#define SXR_FOVEAL_HALF     0.2967059728f /* ~17 deg */

typedef void (XRAPI_PTR *PFN_xrVoidFunction)(void);

typedef struct XrBaseInStructure {
    XrStructureType type;
    const struct XrBaseInStructure *next;
} XrBaseInStructure;

typedef struct XrBaseOutStructure {
    XrStructureType type;
    struct XrBaseOutStructure *next;
} XrBaseOutStructure;

typedef struct XrOffset2Di { int32_t x, y; } XrOffset2Di;
typedef struct XrExtent2Di { int32_t width, height; } XrExtent2Di;
typedef struct XrExtent2Df { float width, height; } XrExtent2Df;
typedef struct XrRect2Di   { XrOffset2Di offset; XrExtent2Di extent; } XrRect2Di;
typedef struct XrQuaternionf { float x, y, z, w; } XrQuaternionf;
typedef struct XrVector2f  { float x, y; } XrVector2f;
typedef struct XrVector3f  { float x, y, z; } XrVector3f;
typedef struct XrPosef     { XrQuaternionf orientation; XrVector3f position; } XrPosef;
typedef struct XrFovf      { float angleLeft, angleRight, angleUp, angleDown; } XrFovf;

typedef struct XrApiLayerProperties {
    XrStructureType type;
    void *next;
    char layerName[XR_MAX_API_LAYER_NAME_SIZE];
    XrVersion specVersion;
    uint32_t layerVersion;
    char description[XR_MAX_API_LAYER_DESCRIPTION_SIZE];
} XrApiLayerProperties;

typedef struct XrExtensionProperties {
    XrStructureType type;
    void *next;
    char extensionName[XR_MAX_EXTENSION_NAME_SIZE];
    uint32_t extensionVersion;
} XrExtensionProperties;

typedef struct XrInstanceProperties {
    XrStructureType type;
    void *next;
    XrVersion runtimeVersion;
    char runtimeName[XR_MAX_RUNTIME_NAME_SIZE];
} XrInstanceProperties;

typedef struct XrSystemGraphicsProperties {
    uint32_t maxSwapchainImageHeight;
    uint32_t maxSwapchainImageWidth;
    uint32_t maxLayerCount;
} XrSystemGraphicsProperties;

typedef struct XrSystemTrackingProperties {
    XrBool32 orientationTracking;
    XrBool32 positionTracking;
} XrSystemTrackingProperties;

typedef struct XrSystemProperties {
    XrStructureType type;
    void *next;
    XrSystemId systemId;
    uint32_t vendorId;
    char systemName[XR_MAX_SYSTEM_NAME_SIZE];
    XrSystemGraphicsProperties graphicsProperties;
    XrSystemTrackingProperties trackingProperties;
} XrSystemProperties;

typedef struct XrSystemEyeGazeInteractionPropertiesEXT {
    XrStructureType type;
    void *next;
    XrBool32 supportsEyeGazeInteraction;
} XrSystemEyeGazeInteractionPropertiesEXT;

typedef struct XrViewConfigurationProperties {
    XrStructureType type;
    void *next;
    XrViewConfigurationType viewConfigurationType;
    XrBool32 fovMutable;
} XrViewConfigurationProperties;

typedef struct XrViewConfigurationView {
    XrStructureType type;
    void *next;
    uint32_t recommendedImageRectWidth;
    uint32_t maxImageRectWidth;
    uint32_t recommendedImageRectHeight;
    uint32_t maxImageRectHeight;
    uint32_t recommendedSwapchainSampleCount;
    uint32_t maxSwapchainSampleCount;
} XrViewConfigurationView;

typedef struct XrSwapchainCreateInfo {
    XrStructureType type;
    const void *next;
    XrFlags64 createFlags;
    XrFlags64 usageFlags;
    int64_t format;
    uint32_t sampleCount;
    uint32_t width;
    uint32_t height;
    uint32_t faceCount;
    uint32_t arraySize;
    uint32_t mipCount;
} XrSwapchainCreateInfo;

typedef struct XrSwapchainSubImage {
    XrSwapchain swapchain;
    XrRect2Di imageRect;
    uint32_t imageArrayIndex;
} XrSwapchainSubImage;

typedef struct XrSwapchainImageD3D12KHR {
    XrStructureType type;
    void *next;
    void *texture;
} XrSwapchainImageD3D12KHR;

typedef struct XrGraphicsBindingD3D12KHR {
    XrStructureType type;
    const void *next;
    void *device;
    void *queue;
} XrGraphicsBindingD3D12KHR;

typedef struct XrGraphicsRequirementsD3D12KHR {
    XrStructureType type;
    void *next;
#ifndef STRATOS_XR_HOST_TEST
    LUID adapterLuid;
    D3D_FEATURE_LEVEL minFeatureLevel;
#else
    struct { uint32_t LowPart; int32_t HighPart; } adapterLuid;
    int32_t minFeatureLevel;
#endif
} XrGraphicsRequirementsD3D12KHR;

typedef struct XrSessionCreateInfo {
    XrStructureType type;
    const void *next;
    XrFlags64 createFlags;
    XrSystemId systemId;
} XrSessionCreateInfo;

typedef struct XrEventDataBuffer {
    XrStructureType type;
    const void *next;
    uint8_t varying[4000];
} XrEventDataBuffer;

typedef struct XrEventDataSessionStateChanged {
    XrStructureType type;
    const void *next;
    XrSession session;
    XrSessionState state;
    XrTime time;
} XrEventDataSessionStateChanged;

typedef struct XrFrameState {
    XrStructureType type;
    void *next;
    XrTime predictedDisplayTime;
    XrDuration predictedDisplayPeriod;
    XrBool32 shouldRender;
} XrFrameState;

typedef struct XrReferenceSpaceCreateInfo {
    XrStructureType type;
    const void *next;
    XrReferenceSpaceType referenceSpaceType;
    XrPosef poseInReferenceSpace;
} XrReferenceSpaceCreateInfo;

typedef struct XrSpaceLocation {
    XrStructureType type;
    void *next;
    XrFlags64 locationFlags;
    XrPosef pose;
} XrSpaceLocation;

typedef struct XrViewLocateInfo {
    XrStructureType type;
    const void *next;
    XrViewConfigurationType viewConfigurationType;
    XrTime displayTime;
    XrSpace space;
} XrViewLocateInfo;

typedef struct XrViewState {
    XrStructureType type;
    void *next;
    XrFlags64 viewStateFlags;
} XrViewState;

typedef struct XrView {
    XrStructureType type;
    void *next;
    XrPosef pose;
    XrFovf fov;
} XrView;

typedef struct XrCompositionLayerBaseHeader {
    XrStructureType type;
    const void *next;
    XrFlags64 layerFlags;
    XrSpace space;
} XrCompositionLayerBaseHeader;

typedef struct XrCompositionLayerDepthInfoKHR {
    XrStructureType type;
    const void *next;
    XrSwapchainSubImage subImage;
    float minDepth;
    float maxDepth;
    float nearZ;
    float farZ;
} XrCompositionLayerDepthInfoKHR;

typedef struct XrCompositionLayerProjectionView {
    XrStructureType type;
    const void *next;
    XrPosef pose;
    XrFovf fov;
    XrSwapchainSubImage subImage;
} XrCompositionLayerProjectionView;

typedef struct XrCompositionLayerProjection {
    XrStructureType type;
    const void *next;
    XrFlags64 layerFlags;
    XrSpace space;
    uint32_t viewCount;
    const XrCompositionLayerProjectionView *views;
} XrCompositionLayerProjection;

typedef struct XrCompositionLayerQuad {
    XrStructureType type;
    const void *next;
    XrFlags64 layerFlags;
    XrSpace space;
    int32_t eyeVisibility;
    XrSwapchainSubImage subImage;
    XrPosef pose;
    XrExtent2Df size;
} XrCompositionLayerQuad;

typedef struct XrFrameEndInfo {
    XrStructureType type;
    const void *next;
    XrTime displayTime;
    int32_t environmentBlendMode;
    uint32_t layerCount;
    const XrCompositionLayerBaseHeader *const *layers;
} XrFrameEndInfo;

typedef struct XrActionStateBoolean {
    XrStructureType type; void *next;
    XrBool32 currentState, changedSinceLastSync;
    XrTime lastChangeTime; XrBool32 isActive;
} XrActionStateBoolean;

typedef struct XrActionStateFloat {
    XrStructureType type; void *next;
    float currentState; XrBool32 changedSinceLastSync;
    XrTime lastChangeTime; XrBool32 isActive;
} XrActionStateFloat;

typedef struct XrActionStateVector2f {
    XrStructureType type; void *next;
    XrVector2f currentState; XrBool32 changedSinceLastSync;
    XrTime lastChangeTime; XrBool32 isActive;
} XrActionStateVector2f;

typedef struct XrActionStatePose {
    XrStructureType type; void *next;
    XrBool32 isActive;
} XrActionStatePose;

typedef struct XrActionSuggestedBinding {
    XrAction action;
    XrPath binding;
} XrActionSuggestedBinding;

typedef struct XrInteractionProfileSuggestedBinding {
    XrStructureType type;
    const void *next;
    XrPath interactionProfile;
    uint32_t countSuggestedBindings;
    const XrActionSuggestedBinding *suggestedBindings;
} XrInteractionProfileSuggestedBinding;

typedef struct XrActionSpaceCreateInfo {
    XrStructureType type;
    const void *next;
    XrAction action;
    XrPath subactionPath;
    XrPosef poseInActionSpace;
} XrActionSpaceCreateInfo;

typedef struct XrActionStateGetInfo {
    XrStructureType type;
    const void *next;
    XrAction action;
    XrPath subactionPath;
} XrActionStateGetInfo;

typedef struct XrEyeGazeSampleTimeEXT {
    XrStructureType type;
    void *next;
    XrTime time;
} XrEyeGazeSampleTimeEXT;

typedef struct XrInteractionProfileState {
    XrStructureType type; void *next;
    XrPath interactionProfile;
} XrInteractionProfileState;

typedef struct XrNegotiateLoaderInfo {
    uint32_t structType;
    uint32_t structVersion;
    size_t structSize;
    uint32_t minInterfaceVersion;
    uint32_t maxInterfaceVersion;
    XrVersion minApiVersion;
    XrVersion maxApiVersion;
} XrNegotiateLoaderInfo;

typedef XrResult (XRAPI_PTR *PFN_xrGetInstanceProcAddr)(XrInstance, const char *, PFN_xrVoidFunction *);

typedef struct XrNegotiateRuntimeRequest {
    uint32_t structType;
    uint32_t structVersion;
    size_t structSize;
    uint32_t runtimeInterfaceVersion;
    XrVersion runtimeApiVersion;
    PFN_xrGetInstanceProcAddr getInstanceProcAddr;
} XrNegotiateRuntimeRequest;

/* ---- vkd3d-proton COM interop definitions (from external/Proton/wineopenxr/vkd3d-proton-interop.h) ---- */
#ifndef STRATOS_XR_HOST_TEST
static const GUID SXR_IID_IDXGIFactory1 =
    { 0x770aae78, 0xf26f, 0x4dba, { 0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87 } };
static const GUID SXR_IID_ID3D12DeviceExt1 =
    { 0x099a73fd, 0x2199, 0x4f45, { 0xbf, 0x48, 0x0e, 0xb8, 0x6f, 0x6f, 0xdb, 0x65 } };
static const GUID SXR_IID_ID3D12DXVKInteropDevice =
    { 0x39da4e09, 0xbd1c, 0x4198, { 0x9f, 0xae, 0x86, 0xbb, 0xe3, 0xbe, 0x41, 0xfd } };

typedef struct SxrID3D12DeviceExt1 SxrID3D12DeviceExt1;
typedef struct SxrID3D12DeviceExt1Vtbl {
    HRESULT (STDMETHODCALLTYPE *QueryInterface)(SxrID3D12DeviceExt1 *, REFIID, void **);
    ULONG   (STDMETHODCALLTYPE *AddRef)(SxrID3D12DeviceExt1 *);
    ULONG   (STDMETHODCALLTYPE *Release)(SxrID3D12DeviceExt1 *);
    HRESULT (STDMETHODCALLTYPE *GetVulkanHandles)(SxrID3D12DeviceExt1 *, void **, void **, void **);
    BOOL    (STDMETHODCALLTYPE *GetExtensionSupport)(SxrID3D12DeviceExt1 *, uint32_t);
    HRESULT (STDMETHODCALLTYPE *CreateCubinComputeShaderWithName)(SxrID3D12DeviceExt1 *, const void *, UINT32, UINT32, UINT32, UINT32, const char *, void **);
    HRESULT (STDMETHODCALLTYPE *DestroyCubinComputeShader)(SxrID3D12DeviceExt1 *, void *);
    HRESULT (STDMETHODCALLTYPE *GetCudaTextureObject)(SxrID3D12DeviceExt1 *, D3D12_CPU_DESCRIPTOR_HANDLE, D3D12_CPU_DESCRIPTOR_HANDLE, UINT32 *);
    HRESULT (STDMETHODCALLTYPE *GetCudaSurfaceObject)(SxrID3D12DeviceExt1 *, D3D12_CPU_DESCRIPTOR_HANDLE, UINT32 *);
    HRESULT (STDMETHODCALLTYPE *CaptureUAVInfo)(SxrID3D12DeviceExt1 *, void *);
    HRESULT (STDMETHODCALLTYPE *CreateResourceFromBorrowedHandle)(SxrID3D12DeviceExt1 *, const D3D12_RESOURCE_DESC1 *, UINT64, ID3D12Resource **);
    HRESULT (STDMETHODCALLTYPE *GetVulkanQueueInfoEx)(SxrID3D12DeviceExt1 *, ID3D12CommandQueue *, void **, UINT32 *, UINT32 *, UINT32 *);
} SxrID3D12DeviceExt1Vtbl;
struct SxrID3D12DeviceExt1 { const SxrID3D12DeviceExt1Vtbl *lpVtbl; };

typedef struct SxrID3D12DXVKInteropDevice SxrID3D12DXVKInteropDevice;
typedef struct SxrID3D12DXVKInteropDeviceVtbl {
    HRESULT (STDMETHODCALLTYPE *QueryInterface)(SxrID3D12DXVKInteropDevice *, REFIID, void **);
    ULONG   (STDMETHODCALLTYPE *AddRef)(SxrID3D12DXVKInteropDevice *);
    ULONG   (STDMETHODCALLTYPE *Release)(SxrID3D12DXVKInteropDevice *);
    HRESULT (STDMETHODCALLTYPE *GetDXGIAdapter)(SxrID3D12DXVKInteropDevice *, REFIID, void **);
    HRESULT (STDMETHODCALLTYPE *GetInstanceExtensions)(SxrID3D12DXVKInteropDevice *, UINT *, const char **);
    HRESULT (STDMETHODCALLTYPE *GetDeviceExtensions)(SxrID3D12DXVKInteropDevice *, UINT *, const char **);
    HRESULT (STDMETHODCALLTYPE *GetDeviceFeatures)(SxrID3D12DXVKInteropDevice *, const void **);
    HRESULT (STDMETHODCALLTYPE *GetVulkanHandles)(SxrID3D12DXVKInteropDevice *, void **, void **, void **);
    HRESULT (STDMETHODCALLTYPE *GetVulkanQueueInfo)(SxrID3D12DXVKInteropDevice *, ID3D12CommandQueue *, void **, UINT32 *);
    void    (STDMETHODCALLTYPE *GetVulkanImageLayout)(SxrID3D12DXVKInteropDevice *, ID3D12Resource *, D3D12_RESOURCE_STATES, uint32_t *);
    HRESULT (STDMETHODCALLTYPE *GetVulkanResourceInfo)(SxrID3D12DXVKInteropDevice *, ID3D12Resource *, UINT64 *, UINT64 *);
    HRESULT (STDMETHODCALLTYPE *LockCommandQueue)(SxrID3D12DXVKInteropDevice *, ID3D12CommandQueue *);
    HRESULT (STDMETHODCALLTYPE *UnlockCommandQueue)(SxrID3D12DXVKInteropDevice *, ID3D12CommandQueue *);
} SxrID3D12DXVKInteropDeviceVtbl;
struct SxrID3D12DXVKInteropDevice { const SxrID3D12DXVKInteropDeviceVtbl *lpVtbl; };
#endif

/* Leave a small audit trail in the probe directory. Never record positions or gaze. */
#ifdef STRATOS_XR_HOST_TEST
#define sxr_log(...) ((void)0)
#else
static void sxr_log(const char *fmt, ...) {
    FILE *file = fopen("C:\\stratos-xr\\vr\\stratos_xr.log", "a");
    if (!file) return;
    va_list args;
    va_start(args, fmt);
    vfprintf(file, fmt, args);
    va_end(args);
    fputc('\n', file);
    fclose(file);
}
#endif

/* ---- Unixlib dispatch ---- */
#ifdef STRATOS_XR_HOST_TEST
extern int32_t stratos_xr_host_unix_call(unsigned int code, void *args);
static int32_t unix_call(unsigned int code, void *args) {
    return stratos_xr_host_unix_call(code, args);
}
static XrTime sxr_now_ns(void) {
    static XrTime t = 1000000000LL;
    t += SXR_FRAME_PERIOD_NS;
    return t;
}
#else
typedef LONG (WINAPI *PFN_NtQueryVirtualMemory)(HANDLE, const void *, int, void *, SIZE_T, SIZE_T *);
typedef LONG (WINAPI *PFN_unix_call_dispatcher)(uint64_t, unsigned int, void *);
#define MemoryWineUnixFuncs 1000
static HMODULE g_module;
static uint64_t g_unix_handle;
static PFN_unix_call_dispatcher g_dispatcher;

static int32_t unix_call(unsigned int code, void *args) {
    if (!g_dispatcher) {
        HMODULE ntdll = GetModuleHandleA("ntdll.dll");
        if (!ntdll) return -1;
        PFN_NtQueryVirtualMemory qvm = (PFN_NtQueryVirtualMemory)(void *)GetProcAddress(ntdll, "NtQueryVirtualMemory");
        PFN_unix_call_dispatcher *dp = (PFN_unix_call_dispatcher *)(void *)GetProcAddress(ntdll, "__wine_unix_call_dispatcher");
        if (!qvm || !dp || !*dp) return -1;
        LONG st = qvm(GetCurrentProcess(), g_module, MemoryWineUnixFuncs, &g_unix_handle, sizeof(g_unix_handle), NULL);
        if (st != 0) {
            sxr_log("MemoryWineUnixFuncs failed status=%08lx", (unsigned long)st);
            return st;
        }
        g_dispatcher = *dp;
    }
    LONG status = g_dispatcher(g_unix_handle, code, args);
    if (status) sxr_log("unix_call op=%u status=%08lx", code, (unsigned long)status);
    return status;
}

static XrTime sxr_now_ns(void) {
    LARGE_INTEGER freq, cnt;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&cnt);
    return (XrTime)((double)cnt.QuadPart * (1e9 / (double)(freq.QuadPart ? freq.QuadPart : 1)));
}
#endif

static const struct { const char *name; uint32_t version; } kExtensions[] = {
    { "XR_KHR_D3D12_enable",                          9 },
    { "XR_VARJO_quad_views",                          2 },
    { "XR_EXT_eye_gaze_interaction",                  2 },
    { "XR_KHR_composition_layer_depth",               6 },
    { "XR_KHR_win32_convert_performance_counter_time", 1 },
};

struct sxr_swapchain_slot {
    int used;
    uint32_t width, height, array_size, is_depth, ahb_format;
    uint32_t ring_slots[WXR_DIRECT_V3_MAX_RING_SIZE];
    uint64_t vk_images[WXR_DIRECT_V3_MAX_RING_SIZE][2];
    void *d3d12_resources[WXR_DIRECT_V3_MAX_RING_SIZE];
    uint32_t acquired_idx;
};

struct sxr_event_item {
    XrSessionState state;
    XrTime time;
};

static struct {
    int instance_alive;
    int session_alive;
    int connected;
    uint64_t frame_counter;
    uint32_t ring_size;
    uint32_t depth_caps;
    uint32_t sr_mode;
    uint32_t interp_mode;
    uint32_t sleep_mirror;
    uint32_t display_w;
    uint32_t display_h;
    XrTime last_frame_time;
    XrSessionState session_state;
    struct sxr_event_item events[SXR_MAX_EVENTS];
    uint32_t ev_head, ev_tail;
    char socket_override[104];
    struct sxr_swapchain_slot swapchains[SXR_MAX_SWAPCHAINS];
    struct {
        int used;
        XrReferenceSpaceType type;
        XrPosef offset;
    } spaces[SXR_MAX_SPACES];
    XrPosef last_head;
    uint64_t returned_frames;
    char paths[SXR_MAX_PATHS][XR_MAX_PATH_LENGTH];
    uint32_t path_count;
    uint8_t gaze_actions[SXR_MAX_ACTIONS];
    uint64_t next_action_set;
    uint64_t next_action;
#ifndef STRATOS_XR_HOST_TEST
    SxrID3D12DeviceExt1 *device_ext;
    SxrID3D12DXVKInteropDevice *dxvk_device;
    ID3D12CommandQueue *d3d12_queue;
    HWND mirror_hwnd;
    RECT mirror_saved_rect;
    int mirror_shrunk;
#endif
} g_rt;

static void queue_session_event(XrSessionState st) {
    g_rt.session_state = st;
    uint32_t next = (g_rt.ev_tail + 1u) % SXR_MAX_EVENTS;
    if (next == g_rt.ev_head) return;
    g_rt.events[g_rt.ev_tail].state = st;
    g_rt.events[g_rt.ev_tail].time = sxr_now_ns();
    g_rt.ev_tail = next;
}

static uint32_t map_dxgi_to_ahb(int64_t fmt, uint32_t *is_depth_out) {
    if (fmt == DXGI_FORMAT_D32_FLOAT_S8X24_UINT) {
        if (is_depth_out) *is_depth_out = 1u;
        return WXR_AHB_FMT_D32_FLOAT_S8_UINT;
    }
    if (fmt == DXGI_FORMAT_D32_FLOAT) {
        if (is_depth_out) *is_depth_out = 1u;
        return WXR_AHB_FMT_D32_FLOAT;
    }
    if (fmt == DXGI_FORMAT_D24_UNORM_S8_UINT) {
        if (is_depth_out) *is_depth_out = 1u;
        return WXR_AHB_FMT_D24_UNORM_S8_UINT;
    }
    if (fmt == DXGI_FORMAT_D16_UNORM) {
        if (is_depth_out) *is_depth_out = 1u;
        return WXR_AHB_FMT_D16_UNORM;
    }
    if (is_depth_out) *is_depth_out = 0u;
    return WXR_AHB_FMT_R8G8B8A8_UNORM;
}

static int is_supported_dxgi_format(int64_t fmt) {
    if (fmt == DXGI_FORMAT_R8G8B8A8_UNORM_SRGB || fmt == DXGI_FORMAT_R8G8B8A8_UNORM) return 1;
    uint32_t caps = g_rt.depth_caps ? g_rt.depth_caps : SXR_DEPTH_CAP_D32F;
    if (fmt == DXGI_FORMAT_D32_FLOAT_S8X24_UINT) return (caps & SXR_DEPTH_CAP_D32F_S8) != 0;
    if (fmt == DXGI_FORMAT_D32_FLOAT)            return (caps & SXR_DEPTH_CAP_D32F) != 0;
    if (fmt == DXGI_FORMAT_D24_UNORM_S8_UINT)    return (caps & SXR_DEPTH_CAP_D24_S8) != 0;
    if (fmt == DXGI_FORMAT_D16_UNORM)            return (caps & SXR_DEPTH_CAP_D16) != 0;
    return 0;
}

#ifndef STRATOS_XR_HOST_TEST
static BOOL CALLBACK find_mirror_hwnd_cb(HWND hwnd, LPARAM lparam) {
    (void)lparam;
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid != GetCurrentProcessId() || !IsWindowVisible(hwnd) || IsIconic(hwnd)) return TRUE;
    char cls[64] = {0};
    if (GetClassNameA(hwnd, cls, (int)sizeof(cls) - 1) > 0 && strcmp(cls, "AceApp") == 0) {
        g_rt.mirror_hwnd = hwnd;
        return FALSE;
    }
    return TRUE;
}

static void sxr_mirror_enter_vr(void) {
    if (!g_rt.sleep_mirror || g_rt.mirror_shrunk) return;
    g_rt.mirror_hwnd = NULL;
    EnumWindows(find_mirror_hwnd_cb, 0);
    if (!g_rt.mirror_hwnd) return;
    RECT rc;
    if (!GetWindowRect(g_rt.mirror_hwnd, &rc)) return;
    if ((rc.right - rc.left) <= 400 && (rc.bottom - rc.top) <= 300) return;
    g_rt.mirror_saved_rect = rc;
    if (SetWindowPos(g_rt.mirror_hwnd, NULL, 0, 0, 320, 180,
                     SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS)) {
        g_rt.mirror_shrunk = 1;
        sxr_log("2D mirror shrunk from %ldx%ld", (long)(rc.right - rc.left), (long)(rc.bottom - rc.top));
    }
}

static void sxr_mirror_leave_vr(void) {
    if (!g_rt.mirror_shrunk || !g_rt.mirror_hwnd) return;
    int w = (int)(g_rt.mirror_saved_rect.right - g_rt.mirror_saved_rect.left);
    int h = (int)(g_rt.mirror_saved_rect.bottom - g_rt.mirror_saved_rect.top);
    if (w > 0 && h > 0 && IsWindow(g_rt.mirror_hwnd)) {
        SetWindowPos(g_rt.mirror_hwnd, NULL, 0, 0, w, h,
                     SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS);
        sxr_log("2D mirror restored to %dx%d", w, h);
    }
    g_rt.mirror_shrunk = 0;
    g_rt.mirror_hwnd = NULL;
}
#endif

static float clampf(float v, float lo, float hi) {
    return v < lo ? lo : (v > hi ? hi : v);
}

static void gaze_quat_to_angles(const float q[4], float *yaw_out, float *pitch_out) {
    float x = q[0], y = q[1], z = q[2], w = q[3];
    float fx = -2.0f * (x * z + w * y);
    float fy = -2.0f * (y * z - w * x);
    float fz = -(1.0f - 2.0f * (x * x + y * y));
    if (fz > -1e-4f) fz = -1e-4f;
    *yaw_out = clampf(atan2f(fx, -fz), -SXR_MAX_FOV_RAD, SXR_MAX_FOV_RAD);
    *pitch_out = clampf(atan2f(fy, sqrtf(fx * fx + fz * fz)), -SXR_MAX_FOV_RAD, SXR_MAX_FOV_RAD);
}

#ifdef STRATOS_XR_HOST_TEST
void stratos_xr_test_set_socket(const char *name) {
    memset(g_rt.socket_override, 0, sizeof(g_rt.socket_override));
    if (name) strncpy(g_rt.socket_override, name, sizeof(g_rt.socket_override) - 1);
}
#endif

/* ==== Instance / System ==== */
static XrResult XRAPI_CALL sxr_EnumerateApiLayerProperties(uint32_t cap, uint32_t *cnt, XrApiLayerProperties *p) {
    (void)cap; (void)p;
    if (!cnt) return XR_ERROR_VALIDATION_FAILURE;
    *cnt = 0;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_EnumerateInstanceExtensionProperties(
    const char *layerName, uint32_t capacity, uint32_t *count, XrExtensionProperties *props) {
    (void)layerName;
    if (!count) return XR_ERROR_VALIDATION_FAILURE;
    uint32_t total = (uint32_t)(sizeof(kExtensions) / sizeof(kExtensions[0]));
    *count = total;
    if (capacity == 0) return XR_SUCCESS;
    if (capacity < total || !props) return XR_ERROR_SIZE_INSUFFICIENT;
    for (uint32_t i = 0; i < total; i++) {
        memset(props[i].extensionName, 0, sizeof(props[i].extensionName));
        strncpy(props[i].extensionName, kExtensions[i].name, XR_MAX_EXTENSION_NAME_SIZE - 1);
        props[i].extensionVersion = kExtensions[i].version;
    }
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_CreateInstance(const void *info, XrInstance *out) {
    (void)info;
    if (!out) return XR_ERROR_VALIDATION_FAILURE;
    memset(&g_rt, 0, sizeof(g_rt));
    g_rt.instance_alive = 1;
    g_rt.ring_size = WXR_DIRECT_V3_RING_SIZE;
    g_rt.depth_caps = SXR_DEPTH_CAP_D32F;
    g_rt.last_head.orientation.w = 1.0f;
    sxr_log("xrCreateInstance StratosXR");
    g_rt.sr_mode = WXR_SR_OFF;
    g_rt.interp_mode = WXR_INTERP_PTW_DEPTH;
    const char *sr = getenv("STRATOS_XR_SR_MODE");
    const char *im = getenv("STRATOS_XR_INTERP_MODE");
    const char *tr = getenv("STRATOS_XR_TRIPLE_RING");
    const char *sm = getenv("STRATOS_XR_SLEEP_MIRROR");
    if (sr && sr[0] >= '0' && sr[0] <= '3') g_rt.sr_mode = (uint32_t)(sr[0] - '0');
    if (im && im[0] >= '0' && im[0] <= '2') g_rt.interp_mode = (uint32_t)(im[0] - '0');
    if (tr && tr[0] == '1') g_rt.ring_size = WXR_DIRECT_V3_MAX_RING_SIZE;
    if (sm && sm[0] == '1') g_rt.sleep_mirror = 1u;
    *out = (XrInstance)1ULL;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_DestroySession(XrSession sess);

static XrResult XRAPI_CALL sxr_DestroyInstance(XrInstance inst) {
    (void)inst;
    if (g_rt.session_alive || g_rt.connected) sxr_DestroySession(1);
    sxr_log("xrDestroyInstance success");
    memset(&g_rt, 0, sizeof(g_rt));
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_GetInstanceProperties(XrInstance inst, XrInstanceProperties *props) {
    (void)inst;
    if (!props) return XR_ERROR_VALIDATION_FAILURE;
    props->runtimeVersion = XR_MAKE_VERSION(0, 3, 0);
    memset(props->runtimeName, 0, sizeof(props->runtimeName));
    strncpy(props->runtimeName, "StratosXR Zero-Copy OpenXR Runtime", XR_MAX_RUNTIME_NAME_SIZE - 1);
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_GetSystem(XrInstance inst, const void *info, XrSystemId *out) {
    (void)inst; (void)info;
    if (!out) return XR_ERROR_VALIDATION_FAILURE;
    *out = (XrSystemId)1ULL;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_GetSystemProperties(XrInstance inst, XrSystemId sys, XrSystemProperties *props) {
    (void)inst;
    if (!props) return XR_ERROR_VALIDATION_FAILURE;
    props->systemId = sys ? sys : 1ULL;
    props->vendorId = 0x2D40u;
    memset(props->systemName, 0, sizeof(props->systemName));
    strncpy(props->systemName, "PICO Space Pro (StratosXR)", XR_MAX_SYSTEM_NAME_SIZE - 1);
    props->graphicsProperties.maxSwapchainImageWidth = 4096u;
    props->graphicsProperties.maxSwapchainImageHeight = 4096u;
    props->graphicsProperties.maxLayerCount = 12u;
    props->trackingProperties.orientationTracking = XR_TRUE;
    props->trackingProperties.positionTracking = XR_TRUE;
    for (XrBaseOutStructure *p = (XrBaseOutStructure *)props->next; p; p = p->next) {
        if (p->type == XR_TYPE_SYSTEM_EYE_GAZE_INTERACTION_PROPERTIES_EXT) {
            ((XrSystemEyeGazeInteractionPropertiesEXT *)p)->supportsEyeGazeInteraction = XR_TRUE;
        }
    }
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_ResultToString(XrInstance inst, XrResult value, char buf[XR_MAX_RESULT_STRING_SIZE]) {
    (void)inst;
    if (!buf) return XR_ERROR_VALIDATION_FAILURE;
    snprintf(buf, XR_MAX_RESULT_STRING_SIZE, value == XR_SUCCESS ? "XR_SUCCESS" : "XR_RESULT_%d", value);
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_StructureTypeToString(XrInstance inst, XrStructureType value, char buf[XR_MAX_STRUCTURE_NAME_SIZE]) {
    (void)inst;
    if (!buf) return XR_ERROR_VALIDATION_FAILURE;
    snprintf(buf, XR_MAX_STRUCTURE_NAME_SIZE, "XR_TYPE_%d", value);
    return XR_SUCCESS;
}

/* ==== View Configurations & Blend Modes ==== */
static XrResult XRAPI_CALL sxr_EnumerateViewConfigurations(
    XrInstance inst, XrSystemId sys, uint32_t cap, uint32_t *cnt, XrViewConfigurationType *types) {
    (void)inst; (void)sys;
    if (!cnt) return XR_ERROR_VALIDATION_FAILURE;
    *cnt = 2u;
    if (cap == 0) return XR_SUCCESS;
    if (cap < 2u || !types) return XR_ERROR_SIZE_INSUFFICIENT;
    types[0] = XR_VIEW_CONFIGURATION_TYPE_PRIMARY_QUAD_VARJO;
    types[1] = XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_GetViewConfigurationProperties(
    XrInstance inst, XrSystemId sys, XrViewConfigurationType type, XrViewConfigurationProperties *props) {
    (void)inst; (void)sys;
    if (!props) return XR_ERROR_VALIDATION_FAILURE;
    if (type != XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO && type != XR_VIEW_CONFIGURATION_TYPE_PRIMARY_QUAD_VARJO)
        return XR_ERROR_VIEW_CONFIGURATION_TYPE_UNSUPPORTED;
    props->viewConfigurationType = type;
    props->fovMutable = (type == XR_VIEW_CONFIGURATION_TYPE_PRIMARY_QUAD_VARJO) ? XR_TRUE : XR_FALSE;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_EnumerateViewConfigurationViews(
    XrInstance inst, XrSystemId sys, XrViewConfigurationType type,
    uint32_t capacity, uint32_t *count, XrViewConfigurationView *views) {
    (void)inst; (void)sys;
    if (!count) return XR_ERROR_VALIDATION_FAILURE;
    if (type == XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO) *count = 2u;
    else if (type == XR_VIEW_CONFIGURATION_TYPE_PRIMARY_QUAD_VARJO) *count = 4u;
    else return XR_ERROR_VIEW_CONFIGURATION_TYPE_UNSUPPORTED;
    if (capacity == 0) return XR_SUCCESS;
    if (capacity < *count || !views) return XR_ERROR_SIZE_INSUFFICIENT;
    for (uint32_t i = 0; i < *count; i++) {
        uint32_t is_foveal = (*count == 4u && i >= 2u) ? 1u : 0u;
        uint32_t w = is_foveal ? WXR_QUAD_FOVEAL_W : WXR_QUAD_PERIPH_W;
        uint32_t h = is_foveal ? WXR_QUAD_FOVEAL_H : WXR_QUAD_PERIPH_H;
        views[i].type = XR_TYPE_VIEW_CONFIGURATION_VIEW;
        views[i].next = NULL;
        views[i].recommendedImageRectWidth = w;
        views[i].maxImageRectWidth = w * 2u;
        views[i].recommendedImageRectHeight = h;
        views[i].maxImageRectHeight = h * 2u;
        views[i].recommendedSwapchainSampleCount = 1u;
        views[i].maxSwapchainSampleCount = 1u;
    }
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_EnumerateEnvironmentBlendModes(
    XrInstance inst, XrSystemId sys, XrViewConfigurationType type,
    uint32_t cap, uint32_t *cnt, XrEnvironmentBlendMode *modes) {
    (void)inst; (void)sys; (void)type;
    if (!cnt) return XR_ERROR_VALIDATION_FAILURE;
    *cnt = 1u;
    if (cap == 0) return XR_SUCCESS;
    if (cap < 1u || !modes) return XR_ERROR_SIZE_INSUFFICIENT;
    modes[0] = XR_ENVIRONMENT_BLEND_MODE_OPAQUE;
    return XR_SUCCESS;
}

/* ==== D3D12 Graphics Requirements & Time Conversion ==== */
static XrResult XRAPI_CALL sxr_GetD3D12GraphicsRequirementsKHR(
    XrInstance inst, XrSystemId sys, XrGraphicsRequirementsD3D12KHR *req) {
    (void)inst; (void)sys;
    if (!req) return XR_ERROR_VALIDATION_FAILURE;
    memset(&req->adapterLuid, 0, sizeof(req->adapterLuid));
#ifndef STRATOS_XR_HOST_TEST
    req->minFeatureLevel = D3D_FEATURE_LEVEL_11_0;
    int found = 0;
    HMODULE dxgi = LoadLibraryA("dxgi.dll");
    if (dxgi) {
        typedef HRESULT (WINAPI *PFN_CreateDXGIFactory1)(REFIID, void **);
        PFN_CreateDXGIFactory1 create_fac = (PFN_CreateDXGIFactory1)(void *)GetProcAddress(dxgi, "CreateDXGIFactory1");
        if (create_fac) {
            IDXGIFactory1 *fac = NULL;
            if (SUCCEEDED(create_fac(&SXR_IID_IDXGIFactory1, (void **)&fac)) && fac) {
                IDXGIAdapter1 *ad = NULL;
                if (SUCCEEDED(IDXGIFactory1_EnumAdapters1(fac, 0, &ad)) && ad) {
                    DXGI_ADAPTER_DESC1 desc;
                    if (SUCCEEDED(IDXGIAdapter1_GetDesc1(ad, &desc))) {
                        req->adapterLuid = desc.AdapterLuid;
                        found = 1;
                    }
                    IDXGIAdapter1_Release(ad);
                }
                IDXGIFactory1_Release(fac);
            }
        }
        FreeLibrary(dxgi);
    }
    sxr_log("xrGetD3D12GraphicsRequirementsKHR adapter=%d", found);
    if (!found) return XR_ERROR_GRAPHICS_DEVICE_INVALID;
#else
    req->minFeatureLevel = 0xb000;
#endif
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_ConvertWin32PerformanceCounterToTimeKHR(
    XrInstance inst, const void *pc_ptr, XrTime *out_time) {
    (void)inst;
    if (!pc_ptr || !out_time) return XR_ERROR_VALIDATION_FAILURE;
#ifndef STRATOS_XR_HOST_TEST
    const LARGE_INTEGER *pc = (const LARGE_INTEGER *)pc_ptr;
    LARGE_INTEGER freq;
    QueryPerformanceFrequency(&freq);
    *out_time = (XrTime)((double)pc->QuadPart * (1e9 / (double)(freq.QuadPart ? freq.QuadPart : 1)));
#else
    *out_time = *(const int64_t *)pc_ptr;
#endif
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_ConvertTimeToWin32PerformanceCounterKHR(
    XrInstance inst, XrTime time, void *out_pc_ptr) {
    (void)inst;
    if (!out_pc_ptr) return XR_ERROR_VALIDATION_FAILURE;
#ifndef STRATOS_XR_HOST_TEST
    LARGE_INTEGER *pc = (LARGE_INTEGER *)out_pc_ptr;
    LARGE_INTEGER freq;
    QueryPerformanceFrequency(&freq);
    pc->QuadPart = (LONGLONG)((double)time * ((double)(freq.QuadPart ? freq.QuadPart : 1) / 1e9));
#else
    *(int64_t *)out_pc_ptr = time;
#endif
    return XR_SUCCESS;
}

/* ==== Session / Events / Frame Loop ==== */
static XrResult XRAPI_CALL sxr_CreateSession(
    XrInstance inst, const XrSessionCreateInfo *info, XrSession *out) {
    (void)inst;
    if (!info || !out) return XR_ERROR_VALIDATION_FAILURE;

    struct sxr_connect_params cp;
    memset(&cp, 0, sizeof(cp));
    cp.abi_version = STRATOS_XR_BRIDGE_ABI;
#ifndef STRATOS_XR_HOST_TEST
    cp.pid = (uint32_t)GetCurrentProcessId();
#endif
    cp.flags = WXR_HELLO_FLAG_QUAD_VIEWS | WXR_HELLO_FLAG_DEPTH_INFO |
               WXR_HELLO_FLAG_EYE_GAZE_SHM | WXR_HELLO_FLAG_SYNC_FD;
    if (g_rt.ring_size == WXR_DIRECT_V3_MAX_RING_SIZE)
        cp.flags |= WXR_HELLO_FLAG_TRIPLE_RING;
    cp.preferred_sr_mode = g_rt.sr_mode;
    cp.preferred_interp_mode = g_rt.interp_mode;
    memcpy(cp.socket_name, g_rt.socket_override, sizeof(cp.socket_name));

    if (unix_call(STRATOS_XR_OP_CONNECT, &cp) != 0)
        return XR_ERROR_RUNTIME_FAILURE;
    g_rt.connected = 1;
    g_rt.display_w = cp.out_display_width;
    g_rt.display_h = cp.out_display_height;

    sxr_log("xrCreateSession connected gaze_shm=%u", cp.out_has_gaze_shm);
    struct sxr_bind_device_params bp = {0};
    const XrBaseInStructure *p = (const XrBaseInStructure *)info->next;
    while (p && p->type != XR_TYPE_GRAPHICS_BINDING_D3D12_KHR) p = p->next;
    if (!p) goto invalid_device;
#ifndef STRATOS_XR_HOST_TEST
    const XrGraphicsBindingD3D12KHR *binding = (const XrGraphicsBindingD3D12KHR *)p;
    ID3D12Device *dev = binding->device;
    ID3D12CommandQueue *queue = binding->queue;
    if (!dev || !queue) goto invalid_device;

    HRESULT hr = ID3D12Device_QueryInterface(dev, &SXR_IID_ID3D12DeviceExt1, (void **)&g_rt.device_ext);
    if (SUCCEEDED(hr))
        hr = ID3D12Device_QueryInterface(dev, &SXR_IID_ID3D12DXVKInteropDevice, (void **)&g_rt.dxvk_device);
    if (FAILED(hr)) {
        sxr_log("vkd3d interop QueryInterface failed hr=%08lx", (unsigned long)hr);
        goto invalid_device;
    }

    void *vi = NULL, *vp = NULL, *vd = NULL, *vq = NULL;
    UINT32 qidx = 0, qflags = 0, qfam = 0;
    hr = g_rt.dxvk_device->lpVtbl->GetVulkanHandles(g_rt.dxvk_device, &vi, &vp, &vd);
    if (SUCCEEDED(hr))
        hr = g_rt.device_ext->lpVtbl->GetVulkanQueueInfoEx(g_rt.device_ext, queue, &vq, &qidx, &qflags, &qfam);
    if (FAILED(hr) || !vi || !vp || !vd || !vq) {
        sxr_log("vkd3d Vulkan handles invalid hr=%08lx", (unsigned long)hr);
        goto invalid_device;
    }
    g_rt.d3d12_queue = queue;
    ID3D12CommandQueue_AddRef(queue);
    bp.vk_instance = (uint64_t)(uintptr_t)vi;
    bp.vk_physical_device = (uint64_t)(uintptr_t)vp;
    bp.vk_device = (uint64_t)(uintptr_t)vd;
    bp.vk_queue = (uint64_t)(uintptr_t)vq;
    bp.vk_queue_family = qfam;
    sxr_log("vkd3d Vulkan handles ready family=%u index=%u", qfam, qidx);
#endif
    if (unix_call(STRATOS_XR_OP_BIND_DEVICE, &bp) != 0) goto invalid_device;
    g_rt.depth_caps = (bp.use_turnip_enabler_fallback & SXR_DEPTH_CAP_ALL);
    if (!g_rt.depth_caps) g_rt.depth_caps = SXR_DEPTH_CAP_D32F;
    sxr_log("xrCreateSession device bound ring=%u depth_caps=0x%x", g_rt.ring_size, g_rt.depth_caps >> 16);
    g_rt.session_alive = 1;
    queue_session_event(XR_SESSION_STATE_READY);
    *out = (XrSession)1ULL;
    return XR_SUCCESS;

invalid_device:
    sxr_DestroySession(1);
    return XR_ERROR_GRAPHICS_DEVICE_INVALID;
}

static XrResult XRAPI_CALL sxr_DestroySwapchain(XrSwapchain sw) {
    if (sw == XR_NULL_HANDLE || sw > SXR_MAX_SWAPCHAINS) return XR_ERROR_HANDLE_INVALID;
    struct sxr_swapchain_slot *sc = &g_rt.swapchains[sw - 1];
    if (!sc->used) return XR_SUCCESS;
    uint32_t rmax = g_rt.ring_size ? g_rt.ring_size : WXR_DIRECT_V3_RING_SIZE;
    for (uint32_t r = 0; r < rmax; r++) {
#ifndef STRATOS_XR_HOST_TEST
        if (sc->d3d12_resources[r]) {
            ID3D12Resource_Release((ID3D12Resource *)sc->d3d12_resources[r]);
            sc->d3d12_resources[r] = NULL;
        }
#endif
        if (sc->ring_slots[r] == UINT32_MAX) continue;
        struct sxr_destroy_buf_params dp = { .slot = sc->ring_slots[r], .reserved = 0 };
        unix_call(STRATOS_XR_OP_DESTROY_BUF, &dp);
    }
    sc->used = 0;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_DestroySession(XrSession sess) {
    (void)sess;
#ifndef STRATOS_XR_HOST_TEST
    sxr_mirror_leave_vr();
#endif
    for (int i = 0; i < SXR_MAX_SWAPCHAINS; i++) {
        if (g_rt.swapchains[i].used) sxr_DestroySwapchain((XrSwapchain)(uint64_t)(i + 1));
    }
    /* Destroy all native Vulkan objects while the COM device is still alive. */
    if (g_rt.connected) {
        unix_call(STRATOS_XR_OP_DISCONNECT, NULL);
        g_rt.connected = 0;
    }
    memset(g_rt.spaces, 0, sizeof(g_rt.spaces));
    g_rt.ev_head = g_rt.ev_tail = 0;
#ifndef STRATOS_XR_HOST_TEST
    if (g_rt.d3d12_queue) { ID3D12CommandQueue_Release(g_rt.d3d12_queue); g_rt.d3d12_queue = NULL; }
    if (g_rt.dxvk_device) { g_rt.dxvk_device->lpVtbl->Release(g_rt.dxvk_device); g_rt.dxvk_device = NULL; }
    if (g_rt.device_ext)  { g_rt.device_ext->lpVtbl->Release(g_rt.device_ext); g_rt.device_ext = NULL; }
#endif
    g_rt.session_alive = 0;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_BeginSession(XrSession sess, const void *info) {
    (void)sess; (void)info;
#ifndef STRATOS_XR_HOST_TEST
    sxr_mirror_enter_vr();
#endif
    queue_session_event(XR_SESSION_STATE_SYNCHRONIZED);
    queue_session_event(XR_SESSION_STATE_VISIBLE);
    queue_session_event(XR_SESSION_STATE_FOCUSED);
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_EndSession(XrSession sess) {
    (void)sess;
#ifndef STRATOS_XR_HOST_TEST
    sxr_mirror_leave_vr();
#endif
    queue_session_event(XR_SESSION_STATE_IDLE);
    queue_session_event(XR_SESSION_STATE_EXITING);
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_RequestExitSession(XrSession sess) {
    (void)sess;
    queue_session_event(XR_SESSION_STATE_STOPPING);
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_PollEvent(XrInstance inst, XrEventDataBuffer *ev) {
    (void)inst;
    if (!ev) return XR_ERROR_VALIDATION_FAILURE;
    if (g_rt.ev_head == g_rt.ev_tail) return XR_EVENT_UNAVAILABLE;
    struct sxr_event_item item = g_rt.events[g_rt.ev_head];
    g_rt.ev_head = (g_rt.ev_head + 1u) % SXR_MAX_EVENTS;
    XrEventDataSessionStateChanged *sc = (XrEventDataSessionStateChanged *)ev;
    sc->type = XR_TYPE_EVENT_DATA_SESSION_STATE_CHANGED;
    sc->next = NULL;
    sc->session = (XrSession)1ULL;
    sc->state = item.state;
    sc->time = item.time;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_WaitFrame(XrSession sess, const void *info, XrFrameState *state) {
    (void)sess; (void)info;
    if (!state) return XR_ERROR_VALIDATION_FAILURE;
    XrTime now = sxr_now_ns();
    if (g_rt.last_frame_time > 0 && now < g_rt.last_frame_time + SXR_FRAME_PERIOD_NS) {
#ifndef STRATOS_XR_HOST_TEST
        DWORD ms = (DWORD)((g_rt.last_frame_time + SXR_FRAME_PERIOD_NS - now) / 1000000LL);
        if (ms > 0 && ms <= 50) Sleep(ms);
#endif
        now = sxr_now_ns();
    }
    g_rt.last_frame_time = now;
    state->predictedDisplayTime = now + SXR_FRAME_PERIOD_NS;
    state->predictedDisplayPeriod = SXR_FRAME_PERIOD_NS;
    state->shouldRender = XR_TRUE;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_BeginFrame(XrSession sess, const void *info) {
    (void)sess; (void)info;
    return XR_SUCCESS;
}

/* ==== Swapchains ==== */
static XrResult XRAPI_CALL sxr_EnumerateSwapchainFormats(XrSession sess, uint32_t cap, uint32_t *cnt, int64_t *fmts) {
    (void)sess;
    if (!cnt) return XR_ERROR_VALIDATION_FAILURE;
    int64_t list[8];
    uint32_t n = 0;
    list[n++] = DXGI_FORMAT_R8G8B8A8_UNORM_SRGB;
    list[n++] = DXGI_FORMAT_R8G8B8A8_UNORM;
    uint32_t caps = g_rt.depth_caps ? g_rt.depth_caps : SXR_DEPTH_CAP_D32F;
    if (caps & SXR_DEPTH_CAP_D32F_S8) list[n++] = DXGI_FORMAT_D32_FLOAT_S8X24_UINT;
    if (caps & SXR_DEPTH_CAP_D32F)    list[n++] = DXGI_FORMAT_D32_FLOAT;
    if (caps & SXR_DEPTH_CAP_D24_S8)  list[n++] = DXGI_FORMAT_D24_UNORM_S8_UINT;
    if (caps & SXR_DEPTH_CAP_D16)     list[n++] = DXGI_FORMAT_D16_UNORM;
    *cnt = n;
    if (cap == 0) return XR_SUCCESS;
    if (cap < n || !fmts) return XR_ERROR_SIZE_INSUFFICIENT;
    memcpy(fmts, list, n * sizeof(int64_t));
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_CreateSwapchain(
    XrSession sess, const XrSwapchainCreateInfo *info, XrSwapchain *out) {
    (void)sess;
    if (!info || !out) return XR_ERROR_VALIDATION_FAILURE;
    sxr_log("xrCreateSwapchain %ux%u layers=%u format=%lld usage=%llu", info->width, info->height,
            info->arraySize, (long long)info->format, (unsigned long long)info->usageFlags);
    if (!is_supported_dxgi_format(info->format)) return XR_ERROR_SWAPCHAIN_FORMAT_UNSUPPORTED;
#ifndef STRATOS_XR_HOST_TEST
    if (!g_rt.device_ext) return XR_ERROR_GRAPHICS_DEVICE_INVALID;
    /* The imported VkImage has exactly one array layer, mip and sample. */
    if (info->arraySize != 1 || info->faceCount != 1 || info->mipCount != 1 || info->sampleCount != 1 ||
        (info->usageFlags & XR_SWAPCHAIN_USAGE_UNORDERED_ACCESS_BIT)) return XR_ERROR_FEATURE_UNSUPPORTED;
#endif
    int idx = -1;
    for (int i = 0; i < SXR_MAX_SWAPCHAINS; i++) {
        if (!g_rt.swapchains[i].used) { idx = i; break; }
    }
    if (idx < 0) return XR_ERROR_OUT_OF_MEMORY;

    struct sxr_swapchain_slot *sc = &g_rt.swapchains[idx];
    memset(sc, 0, sizeof(*sc));
    sc->used = 1;
    memset(sc->ring_slots, 0xff, sizeof(sc->ring_slots));
    sc->width = info->width;
    sc->height = info->height;
    sc->array_size = info->arraySize ? info->arraySize : 1u;
    if (sc->array_size > 2u) sc->array_size = 2u;
    sc->ahb_format = map_dxgi_to_ahb(info->format, &sc->is_depth);

    uint32_t rmax = g_rt.ring_size ? g_rt.ring_size : WXR_DIRECT_V3_RING_SIZE;
    for (uint32_t r = 0; r < rmax; r++) {
        struct sxr_create_buffer_params cp;
        memset(&cp, 0, sizeof(cp));
        cp.width = sc->width;
        cp.height = sc->height;
        cp.array_size = sc->array_size;
        cp.ahb_format = sc->ahb_format;
        cp.is_depth = sc->is_depth;
        if (unix_call(STRATOS_XR_OP_CREATE_BUFFER, &cp) != 0) {
            sxr_DestroySwapchain((XrSwapchain)(idx + 1));
            return XR_ERROR_RUNTIME_FAILURE;
        }
        sc->ring_slots[r] = (uint32_t)cp.out_slot;
        sc->vk_images[r][0] = cp.out_vk_images[0];
        sc->vk_images[r][1] = cp.out_vk_images[1];

#ifndef STRATOS_XR_HOST_TEST
        {
            D3D12_RESOURCE_DESC1 desc;
            memset(&desc, 0, sizeof(desc));
            desc.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
            desc.Alignment = 0;
            desc.Width = sc->width;
            desc.Height = sc->height;
            desc.DepthOrArraySize = (UINT16)sc->array_size;
            desc.MipLevels = info->mipCount ? (UINT16)info->mipCount : 1u;
            desc.Format = (DXGI_FORMAT)info->format;
            desc.SampleDesc.Count = info->sampleCount ? info->sampleCount : 1u;
            desc.SampleDesc.Quality = 0;
            desc.Layout = D3D12_TEXTURE_LAYOUT_UNKNOWN;
            desc.Flags = sc->is_depth ? D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL
                                      : D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET;
            if (sc->is_depth && !(info->usageFlags & XR_SWAPCHAIN_USAGE_SAMPLED_BIT))
                desc.Flags |= D3D12_RESOURCE_FLAG_DENY_SHADER_RESOURCE;

            HRESULT hr = g_rt.device_ext->lpVtbl->CreateResourceFromBorrowedHandle(
                g_rt.device_ext, &desc, cp.out_vk_images[0], (ID3D12Resource **)&sc->d3d12_resources[r]);
            if (FAILED(hr) || !sc->d3d12_resources[r]) {
                sxr_log("CreateResourceFromBorrowedHandle failed hr=%08lx", (unsigned long)hr);
                sxr_DestroySwapchain((XrSwapchain)(uint64_t)(idx + 1));
                return XR_ERROR_RUNTIME_FAILURE;
            }
        }
#else
        sc->d3d12_resources[r] = (void *)(uintptr_t)cp.out_vk_images[0];
#endif
    }
    sxr_log("xrCreateSwapchain ready id=%d", idx + 1);
    *out = (XrSwapchain)(uint64_t)(idx + 1);
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_EnumerateSwapchainImages(
    XrSwapchain sw, uint32_t capacity, uint32_t *count, XrSwapchainImageD3D12KHR *imgs) {
    if (!count || sw == XR_NULL_HANDLE || sw > SXR_MAX_SWAPCHAINS) return XR_ERROR_HANDLE_INVALID;
    struct sxr_swapchain_slot *sc = &g_rt.swapchains[sw - 1];
    if (!sc->used) return XR_ERROR_HANDLE_INVALID;
    uint32_t rmax = g_rt.ring_size ? g_rt.ring_size : WXR_DIRECT_V3_RING_SIZE;
    *count = rmax;
    if (capacity == 0) return XR_SUCCESS;
    if (capacity < rmax || !imgs) return XR_ERROR_SIZE_INSUFFICIENT;
    for (uint32_t r = 0; r < rmax; r++) {
        imgs[r].type = XR_TYPE_SWAPCHAIN_IMAGE_D3D12_KHR;
        imgs[r].next = NULL;
        imgs[r].texture = sc->d3d12_resources[r];
    }
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_AcquireSwapchainImage(XrSwapchain sw, const void *info, uint32_t *index) {
    (void)info;
    if (!index || sw == XR_NULL_HANDLE || sw > SXR_MAX_SWAPCHAINS) return XR_ERROR_HANDLE_INVALID;
    struct sxr_swapchain_slot *sc = &g_rt.swapchains[sw - 1];
    if (!sc->used) return XR_ERROR_HANDLE_INVALID;
    /* EndFrame uses one ring for all color/depth chains, including late joins. */
    uint32_t rmax = g_rt.ring_size ? g_rt.ring_size : WXR_DIRECT_V3_RING_SIZE;
    uint32_t r = (uint32_t)(g_rt.frame_counter % rmax);
    sc->acquired_idx = r;
    *index = r;
    return XR_SUCCESS;
}

typedef struct XrSwapchainImageWaitInfo {
    XrStructureType type;
    const void *next;
    XrDuration timeout;
} XrSwapchainImageWaitInfo;

static XrResult XRAPI_CALL sxr_WaitSwapchainImage(XrSwapchain sw, const XrSwapchainImageWaitInfo *info) {
    if (sw == XR_NULL_HANDLE || sw > SXR_MAX_SWAPCHAINS) return XR_ERROR_HANDLE_INVALID;
    struct sxr_swapchain_slot *sc = &g_rt.swapchains[sw - 1];
    if (!sc->used) return XR_ERROR_HANDLE_INVALID;
    if (!info || info->timeout < 0) return XR_ERROR_VALIDATION_FAILURE;
    uint64_t ms = ((uint64_t)info->timeout + 999999) / 1000000;
    struct sxr_wait_ring_params wp = {
        .ring_index = sc->acquired_idx,
        .timeout_ms = info->timeout == INT64_MAX ? UINT32_MAX :
                      (ms >= UINT32_MAX ? UINT32_MAX - 1 : (uint32_t)ms),
    };
    if (unix_call(STRATOS_XR_OP_WAIT_RING, &wp) != 0) return XR_ERROR_RUNTIME_FAILURE;
    if (wp.out_waited && !wp.out_status) g_rt.returned_frames++;
    return wp.out_status ? XR_TIMEOUT_EXPIRED : XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_ReleaseSwapchainImage(XrSwapchain sw, const void *info) {
    (void)sw; (void)info;
    return XR_SUCCESS;
}

/* ==== Spaces & Views ==== */
static XrResult XRAPI_CALL sxr_EnumerateReferenceSpaces(XrSession sess, uint32_t cap, uint32_t *count,
                                                         XrReferenceSpaceType *spaces) {
    (void)sess;
    static const XrReferenceSpaceType supported[] = {
        XR_REFERENCE_SPACE_TYPE_VIEW, XR_REFERENCE_SPACE_TYPE_LOCAL, XR_REFERENCE_SPACE_TYPE_STAGE
    };
    if (!count) return XR_ERROR_VALIDATION_FAILURE;
    *count = sizeof(supported) / sizeof(supported[0]);
    if (!cap) return XR_SUCCESS;
    if (cap < *count || !spaces) return XR_ERROR_SIZE_INSUFFICIENT;
    memcpy(spaces, supported, sizeof(supported));
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_CreateReferenceSpace(XrSession sess, const XrReferenceSpaceCreateInfo *info, XrSpace *out) {
    (void)sess;
    if (!out || !info) return XR_ERROR_VALIDATION_FAILURE;
    if (info->referenceSpaceType < XR_REFERENCE_SPACE_TYPE_VIEW || info->referenceSpaceType > XR_REFERENCE_SPACE_TYPE_STAGE)
        return XR_ERROR_REFERENCE_SPACE_UNSUPPORTED;
    for (int i = 0; i < SXR_MAX_SPACES; i++) {
        if (!g_rt.spaces[i].used) {
            g_rt.spaces[i].used = 1;
            g_rt.spaces[i].type = info->referenceSpaceType;
            g_rt.spaces[i].offset = info->poseInReferenceSpace;
            *out = (XrSpace)(i + 1);
            return XR_SUCCESS;
        }
    }
    return XR_ERROR_OUT_OF_MEMORY;
}

static XrResult XRAPI_CALL sxr_CreateActionSpace(XrSession sess, const void *info, XrSpace *out) {
    const XrActionSpaceCreateInfo *asci = (const XrActionSpaceCreateInfo *)info;
    XrPosef offset = { .orientation.w = 1.0f };
    int is_gaze = 0;
    if (asci) {
        offset = asci->poseInActionSpace;
        if (offset.orientation.x == 0.0f && offset.orientation.y == 0.0f &&
            offset.orientation.z == 0.0f && offset.orientation.w == 0.0f)
            offset.orientation.w = 1.0f;
        if (asci->action > 0 && asci->action < SXR_MAX_ACTIONS && g_rt.gaze_actions[asci->action])
            is_gaze = 1;
    }
    XrReferenceSpaceCreateInfo ref = { .referenceSpaceType = XR_REFERENCE_SPACE_TYPE_LOCAL,
                                       .poseInReferenceSpace = offset };
    XrResult result = sxr_CreateReferenceSpace(sess, &ref, out);
    if (result == XR_SUCCESS) {
        g_rt.spaces[*out - 1].type = is_gaze ? SXR_SPACE_TYPE_EYE_GAZE : 0;
    }
    return result;
}

static XrResult XRAPI_CALL sxr_GetReferenceSpaceBoundsRect(XrSession sess, XrReferenceSpaceType type, XrExtent2Df *bounds) {
    (void)sess; (void)type;
    if (!bounds) return XR_ERROR_VALIDATION_FAILURE;
    *bounds = (XrExtent2Df){0};
    return XR_SPACE_BOUNDS_UNAVAILABLE;
}

static XrQuaternionf quat_mul(XrQuaternionf a, XrQuaternionf b) {
    return (XrQuaternionf){
        a.w*b.x + a.x*b.w + a.y*b.z - a.z*b.y,
        a.w*b.y - a.x*b.z + a.y*b.w + a.z*b.x,
        a.w*b.z + a.x*b.y - a.y*b.x + a.z*b.w,
        a.w*b.w - a.x*b.x - a.y*b.y - a.z*b.z
    };
}

static XrQuaternionf conjugate(XrQuaternionf q) {
    return (XrQuaternionf){ -q.x, -q.y, -q.z, q.w };
}

static XrPosef compose(XrPosef a, XrPosef b) {
    XrQuaternionf v = { b.position.x, b.position.y, b.position.z, 0 };
    v = quat_mul(quat_mul(a.orientation, v), conjugate(a.orientation));
    return (XrPosef){ quat_mul(a.orientation, b.orientation),
                      { a.position.x + v.x, a.position.y + v.y, a.position.z + v.z } };
}

static XrPosef relative_to(XrPosef base, XrPosef pose) {
    pose.position.x -= base.position.x;
    pose.position.y -= base.position.y;
    pose.position.z -= base.position.z;
    XrPosef inverse = { .orientation = conjugate(base.orientation) };
    return compose(inverse, pose);
}

/* The shared sample is VIEW relative to the host's CurrentSpace. Both LOCAL
 * and STAGE share this origin until the host supplies a separate floor pose.
 * Eye-gaze ActionSpaces are reported by the host relative to VIEW (HeadSpace). */
static XrPosef host_pose_ex(XrSpace space, const XrPosef *gaze_in_view) {
    if (!space || space > SXR_MAX_SPACES || !g_rt.spaces[space - 1].used)
        return (XrPosef){ .orientation.w = 1.0f };
    XrPosef offset = g_rt.spaces[space - 1].offset;
    XrReferenceSpaceType st = g_rt.spaces[space - 1].type;
    if (st == XR_REFERENCE_SPACE_TYPE_VIEW)
        return compose(g_rt.last_head, offset);
    if (st == SXR_SPACE_TYPE_EYE_GAZE && gaze_in_view)
        return compose(g_rt.last_head, compose(*gaze_in_view, offset));
    return offset;
}

static XrPosef host_pose(XrSpace space) {
    return host_pose_ex(space, NULL);
}

static XrResult XRAPI_CALL sxr_LocateSpace(XrSpace sp, XrSpace base, XrTime t, XrSpaceLocation *loc) {
    (void)t;
    if (!loc) return XR_ERROR_VALIDATION_FAILURE;
    if (!sp || sp > SXR_MAX_SPACES || !g_rt.spaces[sp - 1].used ||
        !base || base > SXR_MAX_SPACES || !g_rt.spaces[base - 1].used) return XR_ERROR_HANDLE_INVALID;
    loc->locationFlags = 0;
    XrReferenceSpaceType t_sp = g_rt.spaces[sp - 1].type;
    XrReferenceSpaceType t_base = g_rt.spaces[base - 1].type;
    if (!t_sp || !t_base) return XR_SUCCESS;

    XrPosef gaze_view = { .orientation.w = 1.0f };
    if (t_sp == SXR_SPACE_TYPE_EYE_GAZE || t_base == SXR_SPACE_TYPE_EYE_GAZE) {
        struct sxr_read_gaze_params gp;
        memset(&gp, 0, sizeof(gp));
        unix_call(STRATOS_XR_OP_READ_GAZE, &gp);
        if (!gp.out_valid || !gp.out_state.gaze_valid) return XR_SUCCESS;
        memcpy(&g_rt.last_head.orientation, gp.out_state.head_orientation, sizeof(XrQuaternionf));
        memcpy(&g_rt.last_head.position, gp.out_state.head_position, sizeof(XrVector3f));
        memcpy(&gaze_view.orientation, gp.out_state.gaze_orientation, sizeof(XrQuaternionf));
        memcpy(&gaze_view.position, gp.out_state.gaze_position, sizeof(XrVector3f));
        for (XrBaseOutStructure *out = (XrBaseOutStructure *)loc->next; out; out = out->next) {
            if (out->type == XR_TYPE_EYE_GAZE_SAMPLE_TIME_EXT) {
                XrTime st = gp.out_state.predicted_display_time;
                ((XrEyeGazeSampleTimeEXT *)out)->time = st > 0 ? st : (t > 0 ? t : sxr_now_ns());
            }
        }
    }
    loc->pose = relative_to(host_pose_ex(base, &gaze_view), host_pose_ex(sp, &gaze_view));
    loc->locationFlags = XR_SPACE_LOCATION_ORIENTATION_VALID_BIT | XR_SPACE_LOCATION_POSITION_VALID_BIT |
                         XR_SPACE_LOCATION_ORIENTATION_TRACKED_BIT | XR_SPACE_LOCATION_POSITION_TRACKED_BIT;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_DestroySpace(XrSpace sp) {
    if (!sp || sp > SXR_MAX_SPACES || !g_rt.spaces[sp - 1].used) return XR_ERROR_HANDLE_INVALID;
    g_rt.spaces[sp - 1].used = 0;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_LocateViews(
    XrSession sess, const XrViewLocateInfo *info, XrViewState *state,
    uint32_t capacity, uint32_t *count, XrView *views) {
    (void)sess;
    if (!info || !state || !count) return XR_ERROR_VALIDATION_FAILURE;
    uint32_t need = (info->viewConfigurationType == XR_VIEW_CONFIGURATION_TYPE_PRIMARY_QUAD_VARJO) ? 4u : 2u;
    *count = need;
    if (capacity == 0) return XR_SUCCESS;
    if (capacity < need || !views) return XR_ERROR_SIZE_INSUFFICIENT;

    struct sxr_read_gaze_params gp;
    memset(&gp, 0, sizeof(gp));
    unix_call(STRATOS_XR_OP_READ_GAZE, &gp);

    float half_ipd = (gp.out_valid && gp.out_state.ipd_meters > 0.04f) ? gp.out_state.ipd_meters * 0.5f : 0.0315f;
    float gaze_yaw = 0.0f, gaze_pitch = 0.0f;
    if (gp.out_valid && gp.out_state.gaze_valid) {
        gaze_quat_to_angles(gp.out_state.gaze_orientation, &gaze_yaw, &gaze_pitch);
    }

    if (gp.out_valid) {
        memcpy(&g_rt.last_head.orientation, gp.out_state.head_orientation, sizeof(XrQuaternionf));
        memcpy(&g_rt.last_head.position, gp.out_state.head_position, sizeof(XrVector3f));
    }
    XrPosef head = relative_to(host_pose(info->space), g_rt.last_head);
    for (uint32_t i = 0; i < need; i++) {
        int is_right = (i & 1u) != 0;
        int is_foveal = (need == 4u && i >= 2u);
        views[i].type = XR_TYPE_VIEW;
        views[i].next = NULL;
        XrPosef eye = { .orientation.w = 1.0f, .position.x = is_right ? half_ipd : -half_ipd };
        views[i].pose = compose(head, eye);
        if (!is_foveal) {
            views[i].fov.angleLeft  = -SXR_PERIPH_HALF_H;
            views[i].fov.angleRight =  SXR_PERIPH_HALF_H;
            views[i].fov.angleUp    =  SXR_PERIPH_HALF_V;
            views[i].fov.angleDown  = -SXR_PERIPH_HALF_V;
        } else {
            views[i].fov.angleLeft  = gaze_yaw - SXR_FOVEAL_HALF;
            views[i].fov.angleRight = gaze_yaw + SXR_FOVEAL_HALF;
            views[i].fov.angleUp    = gaze_pitch + SXR_FOVEAL_HALF;
            views[i].fov.angleDown  = gaze_pitch - SXR_FOVEAL_HALF;
        }
    }
    state->viewStateFlags = XR_VIEW_STATE_ORIENTATION_VALID_BIT | XR_VIEW_STATE_POSITION_VALID_BIT |
                            XR_VIEW_STATE_ORIENTATION_TRACKED_BIT | XR_VIEW_STATE_POSITION_TRACKED_BIT;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_EndFrame(XrSession sess, const XrFrameEndInfo *info) {
    (void)sess;
    if (!info) return XR_ERROR_VALIDATION_FAILURE;

    struct sxr_end_frame_params ep;
    memset(&ep, 0, sizeof(ep));
    uint32_t rmax = g_rt.ring_size ? g_rt.ring_size : WXR_DIRECT_V3_RING_SIZE;
    uint32_t ring = (uint32_t)(g_rt.frame_counter % rmax);
    ep.frame.hdr.type = WXR_DIRECT_V3_FRAME;
    ep.frame.hdr.version = WXR_DIRECT_V3_VERSION;
    ep.frame.hdr.payload_size = (uint32_t)(sizeof(ep.frame) - sizeof(ep.frame.hdr));
    ep.frame.frame_id = g_rt.frame_counter + 1;
    ep.frame.display_time = info->displayTime;
    ep.frame.ring_index = ring;
    ep.frame.sr_mode = g_rt.sr_mode;
    ep.frame.interp_mode = g_rt.interp_mode;

    uint32_t out_views = 0, out_quads = 0;
    for (uint32_t li = 0; li < info->layerCount && info->layers; li++) {
        const XrCompositionLayerBaseHeader *base = info->layers[li];
        if (!base) continue;
        if (base->type == XR_TYPE_COMPOSITION_LAYER_PROJECTION) {
            const XrCompositionLayerProjection *proj = (const XrCompositionLayerProjection *)base;
            ep.frame.space = (uint64_t)proj->space;
            for (uint32_t vi = 0; vi < proj->viewCount && out_views < WXR_DIRECT_V3_MAX_VIEWS; vi++) {
                const XrCompositionLayerProjectionView *pv = &proj->views[vi];
                struct wxr_v3_view *dv = &ep.frame.views[out_views++];
                if (pv->subImage.swapchain > 0 && pv->subImage.swapchain <= SXR_MAX_SWAPCHAINS)
                    dv->color_slot = g_rt.swapchains[pv->subImage.swapchain - 1].ring_slots[ring];
                dv->color_layer = pv->subImage.imageArrayIndex;
                dv->is_foveal = (out_views > 2u) ? 1u : 0u;
                dv->rect[0] = pv->subImage.imageRect.offset.x;
                dv->rect[1] = pv->subImage.imageRect.offset.y;
                dv->rect[2] = pv->subImage.imageRect.extent.width;
                dv->rect[3] = pv->subImage.imageRect.extent.height;
                XrPosef pose = compose(host_pose(proj->space), pv->pose);
                memcpy(dv->orientation, &pose.orientation, sizeof(pose.orientation));
                memcpy(dv->position, &pose.position, sizeof(pose.position));
                dv->fov[0] = pv->fov.angleLeft;
                dv->fov[1] = pv->fov.angleRight;
                dv->fov[2] = pv->fov.angleUp;
                dv->fov[3] = pv->fov.angleDown;
                dv->acquire_fd_index = UINT32_MAX;
                for (const XrBaseInStructure *pn = (const XrBaseInStructure *)pv->next; pn; pn = pn->next) {
                    if (pn->type == XR_TYPE_COMPOSITION_LAYER_DEPTH_INFO_KHR) {
                        const XrCompositionLayerDepthInfoKHR *di = (const XrCompositionLayerDepthInfoKHR *)pn;
                        dv->has_depth = 1u;
                        if (di->subImage.swapchain > 0 && di->subImage.swapchain <= SXR_MAX_SWAPCHAINS)
                            dv->depth_slot = g_rt.swapchains[di->subImage.swapchain - 1].ring_slots[ring];
                        dv->depth_layer = di->subImage.imageArrayIndex;
                        int32_t dw = di->subImage.imageRect.extent.width;
                        int32_t dh = di->subImage.imageRect.extent.height;
                        if (dw > 0 && dw <= 65535 && dh > 0 && dh <= 65535)
                            dv->reserved = (uint32_t)(uint16_t)dw | ((uint32_t)(uint16_t)dh << 16);
                        dv->min_depth = di->minDepth;
                        dv->max_depth = di->maxDepth;
                        dv->near_z = di->nearZ;
                        dv->far_z = di->farZ;
                        break;
                    }
                }
            }
        } else if (base->type == XR_TYPE_COMPOSITION_LAYER_QUAD && out_quads < WXR_DIRECT_V3_MAX_QUADS) {
            const XrCompositionLayerQuad *q = (const XrCompositionLayerQuad *)base;
            struct wxr_v3_quad *dq = &ep.frame.quads[out_quads++];
            if (q->subImage.swapchain > 0 && q->subImage.swapchain <= SXR_MAX_SWAPCHAINS)
                dq->color_slot = g_rt.swapchains[q->subImage.swapchain - 1].ring_slots[ring];
            dq->color_layer = q->subImage.imageArrayIndex;
            dq->rect[0] = q->subImage.imageRect.offset.x;
            dq->rect[1] = q->subImage.imageRect.offset.y;
            dq->rect[2] = q->subImage.imageRect.extent.width;
            dq->rect[3] = q->subImage.imageRect.extent.height;
            dq->eye_visibility = (uint32_t)q->eyeVisibility;
            dq->acquire_fd_index = UINT32_MAX;
            dq->orientation[0] = q->pose.orientation.x;
            dq->orientation[1] = q->pose.orientation.y;
            dq->orientation[2] = q->pose.orientation.z;
            dq->orientation[3] = q->pose.orientation.w;
            dq->position[0] = q->pose.position.x;
            dq->position[1] = q->pose.position.y;
            dq->position[2] = q->pose.position.z;
            dq->size[0] = q->size.width;
            dq->size[1] = q->size.height;
        }
    }
    if (!out_views && !out_quads) return XR_SUCCESS;
    ep.frame.view_count = out_views;
    ep.frame.quad_count = out_quads;

#ifndef STRATOS_XR_HOST_TEST
    if (!g_rt.dxvk_device || !g_rt.d3d12_queue ||
        FAILED(g_rt.dxvk_device->lpVtbl->LockCommandQueue(g_rt.dxvk_device, g_rt.d3d12_queue)))
        return XR_ERROR_GRAPHICS_DEVICE_INVALID;
#endif
    int32_t rc = unix_call(STRATOS_XR_OP_END_FRAME, &ep);
#ifndef STRATOS_XR_HOST_TEST
    if (g_rt.dxvk_device && g_rt.d3d12_queue)
        g_rt.dxvk_device->lpVtbl->UnlockCommandQueue(g_rt.dxvk_device, g_rt.d3d12_queue);
#endif
    if (!rc) {
        g_rt.frame_counter++;
        if (g_rt.frame_counter == 1 || g_rt.frame_counter % 150 == 0)
            sxr_log("StratosXR frames=%llu views=%u released=%llu", (unsigned long long)g_rt.frame_counter,
                    out_views, (unsigned long long)g_rt.returned_frames);
    }
    return rc == 0 ? XR_SUCCESS : XR_ERROR_RUNTIME_FAILURE;
}

/* ==== Paths & Actions (neutral valid stubs for hello_xr / MSFS 2024) ==== */
static XrResult XRAPI_CALL sxr_StringToPath(XrInstance inst, const char *str, XrPath *path) {
    (void)inst;
    if (!str || !path || !str[0]) return XR_ERROR_PATH_INVALID;
    for (uint32_t i = 0; i < g_rt.path_count; i++) {
        if (strcmp(g_rt.paths[i], str) == 0) { *path = (XrPath)(i + 1); return XR_SUCCESS; }
    }
    if (g_rt.path_count >= SXR_MAX_PATHS) return XR_ERROR_OUT_OF_MEMORY;
    strncpy(g_rt.paths[g_rt.path_count], str, XR_MAX_PATH_LENGTH - 1);
    *path = (XrPath)(++g_rt.path_count);
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_PathToString(XrInstance inst, XrPath path, uint32_t cap, uint32_t *cnt, char *buf) {
    (void)inst;
    if (!cnt || path == XR_NULL_PATH || path > g_rt.path_count) return XR_ERROR_PATH_INVALID;
    const char *s = g_rt.paths[path - 1];
    uint32_t need = (uint32_t)strlen(s) + 1u;
    *cnt = need;
    if (cap == 0) return XR_SUCCESS;
    if (cap < need || !buf) return XR_ERROR_SIZE_INSUFFICIENT;
    memcpy(buf, s, need);
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_CreateActionSet(XrInstance i, const void *info, XrActionSet *out) {
    (void)i; (void)info;
    if (!out) return XR_ERROR_VALIDATION_FAILURE;
    *out = (XrActionSet)(++g_rt.next_action_set);
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL sxr_DestroyActionSet(XrActionSet as) { (void)as; return XR_SUCCESS; }
static XrResult XRAPI_CALL sxr_CreateAction(XrActionSet as, const void *info, XrAction *out) {
    (void)as; (void)info;
    if (!out) return XR_ERROR_VALIDATION_FAILURE;
    *out = (XrAction)(++g_rt.next_action);
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL sxr_DestroyAction(XrAction a) { (void)a; return XR_SUCCESS; }
static int sxr_path_matches(XrPath path, const char *target) {
    if (path == XR_NULL_PATH || path > g_rt.path_count || !target) return 0;
    return strcmp(g_rt.paths[path - 1], target) == 0;
}

static XrResult XRAPI_CALL sxr_SuggestInteractionProfileBindings(XrInstance i, const void *b) {
    (void)i;
    const XrInteractionProfileSuggestedBinding *sb = (const XrInteractionProfileSuggestedBinding *)b;
    if (sb && sb->suggestedBindings && sb->countSuggestedBindings > 0) {
        int profile_is_gaze = sxr_path_matches(sb->interactionProfile,
                                               "/interaction_profiles/ext/eye_gaze_interaction");
        for (uint32_t k = 0; k < sb->countSuggestedBindings; k++) {
            XrAction act = sb->suggestedBindings[k].action;
            XrPath bp = sb->suggestedBindings[k].binding;
            if (act > 0 && act < SXR_MAX_ACTIONS &&
                (profile_is_gaze ||
                 sxr_path_matches(bp, "/user/eyes_ext/input/gaze_ext/pose") ||
                 sxr_path_matches(bp, "/user/eyes_ext/input/gaze_ext"))) {
                g_rt.gaze_actions[act] = 1u;
            }
        }
    }
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL sxr_AttachSessionActionSets(XrSession s, const void *a) { (void)s; (void)a; return XR_SUCCESS; }
static XrResult XRAPI_CALL sxr_GetCurrentInteractionProfile(XrSession s, XrPath p, XrInteractionProfileState *st) {
    (void)s; (void)p;
    if (!st) return XR_ERROR_VALIDATION_FAILURE;
    st->interactionProfile = XR_NULL_PATH;
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL sxr_GetActionStateBoolean(XrSession s, const void *info, XrActionStateBoolean *st) {
    (void)s; (void)info;
    if (!st) return XR_ERROR_VALIDATION_FAILURE;
    st->currentState = XR_FALSE; st->changedSinceLastSync = XR_FALSE; st->isActive = XR_FALSE;
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL sxr_GetActionStateFloat(XrSession s, const void *info, XrActionStateFloat *st) {
    (void)s; (void)info;
    if (!st) return XR_ERROR_VALIDATION_FAILURE;
    st->currentState = 0.0f; st->changedSinceLastSync = XR_FALSE; st->isActive = XR_FALSE;
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL sxr_GetActionStateVector2f(XrSession s, const void *info, XrActionStateVector2f *st) {
    (void)s; (void)info;
    if (!st) return XR_ERROR_VALIDATION_FAILURE;
    st->currentState.x = 0.0f; st->currentState.y = 0.0f; st->changedSinceLastSync = XR_FALSE; st->isActive = XR_FALSE;
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL sxr_GetActionStatePose(XrSession s, const void *info, XrActionStatePose *st) {
    (void)s;
    if (!st) return XR_ERROR_VALIDATION_FAILURE;
    st->isActive = XR_FALSE;
    const XrActionStateGetInfo *gi = (const XrActionStateGetInfo *)info;
    if (gi && gi->action > 0 && gi->action < SXR_MAX_ACTIONS && g_rt.gaze_actions[gi->action]) {
        struct sxr_read_gaze_params gp;
        memset(&gp, 0, sizeof(gp));
        unix_call(STRATOS_XR_OP_READ_GAZE, &gp);
        if (gp.out_valid && gp.out_state.gaze_valid) st->isActive = XR_TRUE;
    }
    return XR_SUCCESS;
}
static XrResult XRAPI_CALL sxr_SyncActions(XrSession s, const void *info) { (void)s; (void)info; return XR_SUCCESS; }
static XrResult XRAPI_CALL sxr_ApplyHapticFeedback(XrSession s, const void *info, const void *fb) { (void)s; (void)info; (void)fb; return XR_SUCCESS; }
static XrResult XRAPI_CALL sxr_StopHapticFeedback(XrSession s, const void *info) { (void)s; (void)info; return XR_SUCCESS; }

static XrResult XRAPI_CALL sxr_EnumerateBoundSourcesForAction(XrSession sess, const void *info,
        uint32_t capacity, uint32_t *count, XrPath *sources) {
    (void)sess; (void)info; (void)capacity; (void)sources;
    if (!count) return XR_ERROR_VALIDATION_FAILURE;
    *count = 0;
    return XR_SUCCESS;
}

static XrResult XRAPI_CALL sxr_GetInputSourceLocalizedName(XrSession sess, const void *info,
        uint32_t capacity, uint32_t *count, char *name) {
    (void)sess; (void)info; (void)capacity; (void)count; (void)name;
    return XR_ERROR_PATH_UNSUPPORTED;
}

/* ==== Dispatch & Exports ==== */
SXR_EXPORT XrResult XRAPI_CALL xrGetInstanceProcAddr(
    XrInstance inst, const char *name, PFN_xrVoidFunction *fn) {
    (void)inst;
    if (!name || !fn) return XR_ERROR_VALIDATION_FAILURE;
#define MAP(sym, impl) if (strcmp(name, #sym) == 0) { *fn = (PFN_xrVoidFunction)(void *)impl; return XR_SUCCESS; }
    MAP(xrGetInstanceProcAddr,                    xrGetInstanceProcAddr)
    MAP(xrEnumerateApiLayerProperties,            sxr_EnumerateApiLayerProperties)
    MAP(xrEnumerateInstanceExtensionProperties,   sxr_EnumerateInstanceExtensionProperties)
    MAP(xrCreateInstance,                         sxr_CreateInstance)
    MAP(xrDestroyInstance,                        sxr_DestroyInstance)
    MAP(xrGetInstanceProperties,                  sxr_GetInstanceProperties)
    MAP(xrGetSystem,                              sxr_GetSystem)
    MAP(xrGetSystemProperties,                    sxr_GetSystemProperties)
    MAP(xrResultToString,                         sxr_ResultToString)
    MAP(xrStructureTypeToString,                  sxr_StructureTypeToString)
    MAP(xrEnumerateViewConfigurations,            sxr_EnumerateViewConfigurations)
    MAP(xrGetViewConfigurationProperties,         sxr_GetViewConfigurationProperties)
    MAP(xrEnumerateViewConfigurationViews,        sxr_EnumerateViewConfigurationViews)
    MAP(xrEnumerateEnvironmentBlendModes,         sxr_EnumerateEnvironmentBlendModes)
    MAP(xrGetD3D12GraphicsRequirementsKHR,        sxr_GetD3D12GraphicsRequirementsKHR)
    MAP(xrConvertWin32PerformanceCounterToTimeKHR, sxr_ConvertWin32PerformanceCounterToTimeKHR)
    MAP(xrConvertTimeToWin32PerformanceCounterKHR, sxr_ConvertTimeToWin32PerformanceCounterKHR)
    MAP(xrCreateSession,                          sxr_CreateSession)
    MAP(xrDestroySession,                         sxr_DestroySession)
    MAP(xrBeginSession,                           sxr_BeginSession)
    MAP(xrEndSession,                             sxr_EndSession)
    MAP(xrRequestExitSession,                     sxr_RequestExitSession)
    MAP(xrPollEvent,                              sxr_PollEvent)
    MAP(xrWaitFrame,                              sxr_WaitFrame)
    MAP(xrBeginFrame,                             sxr_BeginFrame)
    MAP(xrEndFrame,                               sxr_EndFrame)
    MAP(xrEnumerateReferenceSpaces,               sxr_EnumerateReferenceSpaces)
    MAP(xrCreateReferenceSpace,                   sxr_CreateReferenceSpace)
    MAP(xrCreateActionSpace,                      sxr_CreateActionSpace)
    MAP(xrGetReferenceSpaceBoundsRect,            sxr_GetReferenceSpaceBoundsRect)
    MAP(xrLocateSpace,                            sxr_LocateSpace)
    MAP(xrDestroySpace,                           sxr_DestroySpace)
    MAP(xrLocateViews,                            sxr_LocateViews)
    MAP(xrEnumerateSwapchainFormats,              sxr_EnumerateSwapchainFormats)
    MAP(xrCreateSwapchain,                        sxr_CreateSwapchain)
    MAP(xrDestroySwapchain,                       sxr_DestroySwapchain)
    MAP(xrEnumerateSwapchainImages,               sxr_EnumerateSwapchainImages)
    MAP(xrAcquireSwapchainImage,                  sxr_AcquireSwapchainImage)
    MAP(xrWaitSwapchainImage,                     sxr_WaitSwapchainImage)
    MAP(xrReleaseSwapchainImage,                  sxr_ReleaseSwapchainImage)
    MAP(xrStringToPath,                           sxr_StringToPath)
    MAP(xrPathToString,                           sxr_PathToString)
    MAP(xrCreateActionSet,                        sxr_CreateActionSet)
    MAP(xrDestroyActionSet,                       sxr_DestroyActionSet)
    MAP(xrCreateAction,                           sxr_CreateAction)
    MAP(xrDestroyAction,                          sxr_DestroyAction)
    MAP(xrSuggestInteractionProfileBindings,      sxr_SuggestInteractionProfileBindings)
    MAP(xrAttachSessionActionSets,                sxr_AttachSessionActionSets)
    MAP(xrGetCurrentInteractionProfile,           sxr_GetCurrentInteractionProfile)
    MAP(xrGetActionStateBoolean,                  sxr_GetActionStateBoolean)
    MAP(xrGetActionStateFloat,                    sxr_GetActionStateFloat)
    MAP(xrGetActionStateVector2f,                 sxr_GetActionStateVector2f)
    MAP(xrGetActionStatePose,                     sxr_GetActionStatePose)
    MAP(xrEnumerateBoundSourcesForAction,          sxr_EnumerateBoundSourcesForAction)
    MAP(xrGetInputSourceLocalizedName,             sxr_GetInputSourceLocalizedName)
    MAP(xrSyncActions,                            sxr_SyncActions)
    MAP(xrApplyHapticFeedback,                    sxr_ApplyHapticFeedback)
    MAP(xrStopHapticFeedback,                     sxr_StopHapticFeedback)
#undef MAP
    *fn = NULL;
    return XR_ERROR_FUNCTION_UNSUPPORTED;
}

SXR_EXPORT XrResult XRAPI_CALL xrNegotiateLoaderRuntimeInterface(
    const XrNegotiateLoaderInfo *loaderInfo, XrNegotiateRuntimeRequest *runtimeRequest) {
    if (!loaderInfo || !runtimeRequest) return XR_ERROR_VALIDATION_FAILURE;
    sxr_log("xrNegotiateLoaderRuntimeInterface");
    runtimeRequest->runtimeInterfaceVersion = XR_CURRENT_LOADER_RUNTIME_VERSION;
    runtimeRequest->runtimeApiVersion = XR_MAKE_VERSION(1, 1, 0);
    runtimeRequest->getInstanceProcAddr = xrGetInstanceProcAddr;
    return XR_SUCCESS;
}

#ifndef STRATOS_XR_HOST_TEST
BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        g_module = instance;
        DisableThreadLibraryCalls(instance);
    }
    return TRUE;
}
#endif
