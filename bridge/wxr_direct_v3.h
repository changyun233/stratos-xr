/*
 * wxr_direct_v3.h — StratosXR WXR_DIRECT_V3 Zero-Copy Quad-Views Protocol
 *
 * Strictly fixed-width ABI safe across:
 *   - Windows PE ARM64EC / x86_64 (LLP64)
 *   - Android AArch64 Bionic (LP64)
 *   - Linux x86_64 host tests (LP64)
 *
 * ZERO `long`, `size_t`, `bool`, or raw pointers in any wire/shared struct.
 * Transport: AF_UNIX SOCK_SEQPACKET @winlatorxr.direct + SCM_RIGHTS fds.
 */
#ifndef STRATOS_WXR_DIRECT_V3_H
#define STRATOS_WXR_DIRECT_V3_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define WXR_DIRECT_V3_SOCKET      "winlatorxr.direct"
#define WXR_DIRECT_V3_VERSION     3u
#define WXR_DIRECT_V3_MAX_VIEWS   4u   /* 0,1 = peripheral (960x888); 2,3 = foveal (1440x1440) */
#define WXR_DIRECT_V3_MAX_QUADS   4u
#define WXR_DIRECT_V3_RING_SIZE     2u
#define WXR_DIRECT_V3_MAX_RING_SIZE 3u
#define WXR_DIRECT_V3_MAX_FDS       12u

/* Default MSFS 2024 Quad-Views dimensions */
#define WXR_QUAD_PERIPH_W         960u
#define WXR_QUAD_PERIPH_H         888u
#define WXR_QUAD_FOVEAL_W         1440u
#define WXR_QUAD_FOVEAL_H         1440u

/* Message types */
enum {
    WXR_DIRECT_V3_HELLO   = 1u,
    WXR_DIRECT_V3_BUFFER  = 2u,
    WXR_DIRECT_V3_FRAME   = 3u,
    WXR_DIRECT_V3_RELEASE = 4u,
    WXR_DIRECT_V3_WELCOME = 5u
};

/* SR modes (matches docs/PICO_QUALCOMM_SR_INTERP.md) */
enum {
    WXR_SR_OFF          = 0u,
    WXR_SR_PICO_SR      = 1u,
    WXR_SR_PICO_SHARPEN = 2u,
    WXR_SR_SGSR1        = 3u
};

/* Frame interpolation modes */
enum {
    WXR_INTERP_NONE      = 0u,
    WXR_INTERP_PTW_DEPTH = 1u,
    WXR_INTERP_QCOM_APPSW = 2u
};

/* AHardwareBuffer format constants (exact match with <android/hardware_buffer.h>) */
#define WXR_AHB_FMT_R8G8B8A8_UNORM       1u
#define WXR_AHB_FMT_R8G8B8X8_UNORM       2u
#define WXR_AHB_FMT_D16_UNORM            0x30u
#define WXR_AHB_FMT_D24_UNORM            0x31u
#define WXR_AHB_FMT_D24_UNORM_S8_UINT    0x32u
#define WXR_AHB_FMT_D32_FLOAT            0x33u
#define WXR_AHB_FMT_D32_FLOAT_S8_UINT    0x34u

/* HELLO flags */
#define WXR_HELLO_FLAG_QUAD_VIEWS    (1u << 0)
#define WXR_HELLO_FLAG_DEPTH_INFO    (1u << 1)
#define WXR_HELLO_FLAG_EYE_GAZE_SHM  (1u << 2)
#define WXR_HELLO_FLAG_SYNC_FD       (1u << 3)
#define WXR_HELLO_FLAG_TRIPLE_RING   (1u << 4)

/* Header (16 bytes) */
struct wxr_v3_msg_hdr {
    uint32_t type;
    uint32_t version;
    uint32_t payload_size;
    uint32_t reserved;
};

/* HELLO: client -> host (32 bytes total) */
struct wxr_v3_hello {
    struct wxr_v3_msg_hdr hdr;
    uint32_t pid;
    uint32_t flags;
    uint32_t preferred_sr_mode;
    uint32_t preferred_interp_mode;
};

/* WELCOME: host -> client (32 bytes total; optional SCM_RIGHTS gaze shm fd) */
struct wxr_v3_welcome {
    struct wxr_v3_msg_hdr hdr;
    uint32_t has_gaze_shm;
    uint32_t display_width;
    uint32_t display_height;
    uint32_t reserved;
};

/* BUFFER: client -> host (48 bytes total; accompanied by AHardwareBuffer) */
struct wxr_v3_buffer {
    struct wxr_v3_msg_hdr hdr;
    uint32_t slot;
    uint32_t layer;
    uint32_t width;
    uint32_t height;
    uint32_t ahb_format;
    uint32_t is_depth;
    uint64_t ahb_usage;
};

/* Single projection view descriptor (108 bytes) */
struct wxr_v3_view {
    uint32_t color_slot;
    uint32_t color_layer;
    uint32_t depth_slot;
    uint32_t depth_layer;
    uint32_t has_depth;
    uint32_t is_foveal;       /* 0 = peripheral (0,1), 1 = foveal inset (2,3) */
    int32_t  rect[4];         /* x, y, width, height */
    float    orientation[4];  /* quaternion x, y, z, w */
    float    position[3];     /* x, y, z */
    float    fov[4];          /* angleLeft, angleRight, angleUp, angleDown (rad) */
    float    near_z;
    float    far_z;
    float    min_depth;
    float    max_depth;
    uint32_t acquire_fd_index; /* index in SCM_RIGHTS array, or UINT32_MAX */
    uint32_t reserved;
};

/* Single quad layer descriptor (72 bytes) */
struct wxr_v3_quad {
    uint32_t color_slot;
    uint32_t color_layer;
    int32_t  rect[4];         /* x, y, width, height */
    uint32_t eye_visibility;  /* 0 = both, 1 = left, 2 = right */
    uint32_t acquire_fd_index;/* index in SCM_RIGHTS array, or UINT32_MAX */
    float    orientation[4];  /* quaternion x, y, z, w */
    float    position[3];     /* x, y, z */
    float    size[2];         /* width, height in meters */
    float    reserved;
};

/* FRAME: client -> host (784 bytes total; + SCM_RIGHTS acquire sync fds) */
struct wxr_v3_frame {
    struct wxr_v3_msg_hdr hdr;
    uint64_t frame_id;
    int64_t  display_time;
    uint64_t space;
    uint32_t ring_index;
    uint32_t view_count;
    uint32_t quad_count;
    uint32_t sr_mode;
    uint32_t interp_mode;
    uint32_t fd_count;
    struct wxr_v3_view views[WXR_DIRECT_V3_MAX_VIEWS];
    struct wxr_v3_quad quads[WXR_DIRECT_V3_MAX_QUADS];
};

/* RELEASE: host -> client (40 bytes total; optional SCM_RIGHTS release_sync_fd) */
struct wxr_v3_release {
    struct wxr_v3_msg_hdr hdr;
    uint64_t frame_id;
    uint32_t ring_index;
    uint32_t has_sync_fd;
    uint32_t status;
    uint32_t reserved;
};

/* Lock-free seqlock shared page mapped read-only in container, written by host :vr_process. */
#define STRATOS_XR_GAZE_MAGIC 0x53585247u /* "SXRG" */

struct stratos_xr_gaze_shm {
    uint64_t seq;                    /* odd = write in progress, even = stable */
    uint32_t magic;                  /* STRATOS_XR_GAZE_MAGIC */
    uint32_t gaze_valid;             /* 1 if gaze_orientation is live from Luna */
    uint32_t session_active;         /* 1 if XR session is focused/visible */
    uint32_t refresh_hz_x100;        /* e.g. 9000 for 90.00 Hz, 7200 for 72.00 Hz */
    int64_t  predicted_display_time;
    int64_t  display_period;
    float    gaze_orientation[4];    /* x, y, z, w */
    float    gaze_position[3];       /* x, y, z */
    float    head_orientation[4];    /* x, y, z, w */
    float    head_position[3];       /* x, y, z */
    float    ipd_meters;
    float    reserved[3];
};

/* Compile-time cross-ABI size invariants (LLP64 == LP64, zero implicit padding) */
_Static_assert(sizeof(struct wxr_v3_msg_hdr) == 16, "wxr_v3_msg_hdr size");
_Static_assert(sizeof(struct wxr_v3_hello) == 32, "wxr_v3_hello size");
_Static_assert(sizeof(struct wxr_v3_welcome) == 32, "wxr_v3_welcome size");
_Static_assert(sizeof(struct wxr_v3_buffer) == 48, "wxr_v3_buffer size");
_Static_assert(sizeof(struct wxr_v3_view) == 108, "wxr_v3_view size");
_Static_assert(sizeof(struct wxr_v3_quad) == 72, "wxr_v3_quad size");
_Static_assert(sizeof(struct wxr_v3_frame) == 784, "wxr_v3_frame size");
_Static_assert(sizeof(struct wxr_v3_release) == 40, "wxr_v3_release size");
_Static_assert(sizeof(struct stratos_xr_gaze_shm) == 112, "stratos_xr_gaze_shm size");

/* Lock-free seqlock writer (called exclusively by host :vr_process). */
static inline void stratos_gaze_shm_write(struct stratos_xr_gaze_shm *shm,
                                          const struct stratos_xr_gaze_shm *src) {
    uint64_t s = __atomic_load_n(&shm->seq, __ATOMIC_RELAXED);
    __atomic_store_n(&shm->seq, s + 1u, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_RELEASE); /* order odd seq before payload stores */
    shm->magic = STRATOS_XR_GAZE_MAGIC;
    shm->gaze_valid = src->gaze_valid;
    shm->session_active = src->session_active;
    shm->refresh_hz_x100 = src->refresh_hz_x100;
    shm->predicted_display_time = src->predicted_display_time;
    shm->display_period = src->display_period;
    for (int i = 0; i < 4; i++) shm->gaze_orientation[i] = src->gaze_orientation[i];
    for (int i = 0; i < 3; i++) shm->gaze_position[i] = src->gaze_position[i];
    for (int i = 0; i < 4; i++) shm->head_orientation[i] = src->head_orientation[i];
    for (int i = 0; i < 3; i++) shm->head_position[i] = src->head_position[i];
    shm->ipd_meters = src->ipd_meters;
    __atomic_store_n(&shm->seq, s + 2u, __ATOMIC_RELEASE);
}

/* Lock-free seqlock reader (zero syscalls; called by container OpenXR runtime). */
static inline int stratos_gaze_shm_read(const struct stratos_xr_gaze_shm *shm,
                                        struct stratos_xr_gaze_shm *dst) {
    if (!shm || !dst) return 0;
    for (int tries = 0; tries < 8; tries++) {
        uint64_t s1 = __atomic_load_n(&shm->seq, __ATOMIC_ACQUIRE);
        if (s1 & 1u) continue;
        uint32_t magic = shm->magic;
        if (magic != STRATOS_XR_GAZE_MAGIC) return 0;
        dst->seq = s1;
        dst->magic = magic;
        dst->gaze_valid = shm->gaze_valid;
        dst->session_active = shm->session_active;
        dst->refresh_hz_x100 = shm->refresh_hz_x100;
        dst->predicted_display_time = shm->predicted_display_time;
        dst->display_period = shm->display_period;
        for (int i = 0; i < 4; i++) dst->gaze_orientation[i] = shm->gaze_orientation[i];
        for (int i = 0; i < 3; i++) dst->gaze_position[i] = shm->gaze_position[i];
        for (int i = 0; i < 4; i++) dst->head_orientation[i] = shm->head_orientation[i];
        for (int i = 0; i < 3; i++) dst->head_position[i] = shm->head_position[i];
        dst->ipd_meters = shm->ipd_meters;
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        uint64_t s2 = __atomic_load_n(&shm->seq, __ATOMIC_ACQUIRE);
        if (s1 == s2) return 1;
    }
    return 0;
}

#ifdef __cplusplus
}
#endif

#endif /* STRATOS_WXR_DIRECT_V3_H */
