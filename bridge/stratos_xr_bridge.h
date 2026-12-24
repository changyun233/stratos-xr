/*
 * stratos_xr_bridge.h — PE <-> Bionic Unixlib ABI for StratosXR Zero-Copy OpenXR Runtime
 *
 * Strictly fixed-width types ONLY across UNIX_CALL (__wine_unix_call_dispatcher).
 * ZERO `long`, `size_t`, `bool`, or raw pointers inside parameter structs.
 */
#ifndef STRATOS_XR_BRIDGE_H
#define STRATOS_XR_BRIDGE_H

#include <stdint.h>
#include "wxr_direct_v3.h"

#ifdef __cplusplus
extern "C" {
#endif

#define STRATOS_XR_BRIDGE_ABI 1u
#define STRATOS_XR_MAX_SLOTS  64u

/* Unixlib call codes (match __wine_unix_call_funcs[] order in stratos_xr_unix.c) */
enum stratos_xr_unix_op {
    STRATOS_XR_OP_CONNECT       = 0u,
    STRATOS_XR_OP_DISCONNECT    = 1u,
    STRATOS_XR_OP_BIND_DEVICE   = 2u,
    STRATOS_XR_OP_CREATE_BUFFER = 3u,
    STRATOS_XR_OP_DESTROY_BUF   = 4u,
    STRATOS_XR_OP_READ_GAZE     = 5u,
    STRATOS_XR_OP_END_FRAME     = 6u,
    STRATOS_XR_OP_WAIT_RING     = 7u,
    STRATOS_XR_OP_COUNT         = 8u
};

/* CONNECT: establish AF_UNIX SOCK_SEQPACKET to @winlatorxr.direct (or override socket path) */
struct sxr_connect_params {
    uint32_t abi_version;
    uint32_t pid;
    uint32_t flags;
    uint32_t preferred_sr_mode;
    uint32_t preferred_interp_mode;
    uint32_t out_has_gaze_shm;
    uint32_t out_display_width;
    uint32_t out_display_height;
    char     socket_name[104]; /* optional override; empty => abstract "@winlatorxr.direct" */
};

/* Depth format capability bits returned in upper 16 bits of use_turnip_enabler_fallback */
#define SXR_DEPTH_CAP_D32F_S8  (1u << 16)
#define SXR_DEPTH_CAP_D32F     (1u << 17)
#define SXR_DEPTH_CAP_D24_S8   (1u << 18)
#define SXR_DEPTH_CAP_D16      (1u << 19)
#define SXR_DEPTH_CAP_ALL      (SXR_DEPTH_CAP_D32F_S8 | SXR_DEPTH_CAP_D32F | SXR_DEPTH_CAP_D24_S8 | SXR_DEPTH_CAP_D16)

/* BIND_DEVICE: bind native Turnip VkDevice / VkQueue handles from vkd3d-proton */
struct sxr_bind_device_params {
    uint64_t vk_instance;
    uint64_t vk_physical_device;
    uint64_t vk_device;
    uint64_t vk_queue;
    uint32_t vk_queue_family;
    uint32_t use_turnip_enabler_fallback; /* bit 0: in fallback; bits 16..19: out SXR_DEPTH_CAP_* */
    uint64_t out_resolved_device;
};

/* CREATE_BUFFER: allocate AHardwareBuffer, import as VkImage on Turnip VkDevice,
 * send AHB once to :vr_process via WXR_DIRECT_V3_BUFFER, return borrowed VkImage handle. */
struct sxr_create_buffer_params {
    uint32_t width;
    uint32_t height;
    uint32_t array_size;      /* 1 or 2 */
    uint32_t ahb_format;      /* WXR_AHB_FMT_* */
    uint32_t is_depth;        /* 0 = color, 1 = depth */
    uint32_t reserved;
    uint64_t out_slot;
    uint64_t out_vk_images[2];/* borrowed VkImage handles for array layers 0..array_size-1 */
};

/* DESTROY_BUF: release AHB + VkImage + VkDeviceMemory for a slot */
struct sxr_destroy_buf_params {
    uint32_t slot;
    uint32_t reserved;
};

/* READ_GAZE: zero-syscall seqlock read from mapped stratos_xr_gaze_shm */
struct sxr_read_gaze_params {
    uint32_t out_valid;
    uint32_t reserved;
    struct stratos_xr_gaze_shm out_state;
};

/* END_FRAME: export acquire sync_fd(s) + send WXR_DIRECT_V3_FRAME */
struct sxr_end_frame_params {
    struct wxr_v3_frame frame;
    uint32_t out_released_frames;
    uint32_t out_had_sync_fd;
};

/* WAIT_RING: wait on prior release_sync_fd for ring_index before reusing its swapchain image */
struct sxr_wait_ring_params {
    uint32_t ring_index;
    uint32_t timeout_ms; /* 0 probes, UINT32_MAX waits indefinitely */
    uint32_t out_waited;
    uint32_t out_status; /* 0 ready, 1 timed out and retryable */
};

_Static_assert(sizeof(struct sxr_connect_params) == 136, "sxr_connect_params size");
_Static_assert(sizeof(struct sxr_bind_device_params) == 48, "sxr_bind_device_params size");
_Static_assert(sizeof(struct sxr_create_buffer_params) == 48, "sxr_create_buffer_params size");
_Static_assert(sizeof(struct sxr_destroy_buf_params) == 8, "sxr_destroy_buf_params size");
_Static_assert(sizeof(struct sxr_read_gaze_params) == 120, "sxr_read_gaze_params size");
_Static_assert(sizeof(struct sxr_end_frame_params) == 792, "sxr_end_frame_params size");
_Static_assert(sizeof(struct sxr_wait_ring_params) == 16, "sxr_wait_ring_params size");

#ifdef __cplusplus
}
#endif

#endif /* STRATOS_XR_BRIDGE_H */
