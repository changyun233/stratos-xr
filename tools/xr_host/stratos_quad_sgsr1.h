/*
 * stratos_quad_sgsr1.h — Stage A Host Compositor Shader, Feathering,
 * Bidirectional EGL Native Fence Sync, and PICO Layer Settings Builder.
 */
#ifndef STRATOS_QUAD_SGSR1_H
#define STRATOS_QUAD_SGSR1_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Matches OpenXR XR_FB_composition_layer_settings flag bits */
#define STRATOS_XR_LS_NORMAL_SR_BIT      0x00000001ull
#define STRATOS_XR_LS_QUALITY_SR_BIT     0x00000002ull
#define STRATOS_XR_LS_NORMAL_SHARP_BIT   0x00000004ull
#define STRATOS_XR_LS_QUALITY_SHARP_BIT  0x00000008ull

/* Default foveal feather band width in normalized inset UV space:
 * 2.5 deg / 31.4 deg inset span = 0.0796 (each border ~8%). */
#define STRATOS_DEFAULT_FEATHER_DEG      2.5f
#define STRATOS_DEFAULT_INSET_FOV_DEG    31.4f
#define STRATOS_MAX_PICO_SR_LAYERS       2u

/* Layer-settings policy state per xrEndFrame */
struct stratos_pico_ls_state {
    uint32_t sr_layers_used;
    uint32_t reserved;
};

/* Enforces PICO OS 6 compositor rules:
 *  1) Super-Resolution XOR Sharpening on any single eye buffer (SR wins if both requested).
 *  2) Super-Resolution enabled on at most 2 layers per frame (avoids tearing/auto-disable).
 * Returns the sanitized XrCompositionLayerSettingsFlagsFB bitmask (0 if none should be chained). */
uint64_t stratos_pico_sanitize_layer_settings(struct stratos_pico_ls_state *state,
                                              uint32_t sr_mode,
                                              int quality,
                                              int want_sharpen);

/* Raised-cosine alpha feather factor for a foveal inset pixel at normalized UV (u, v) in [0, 1].
 * feather_frac is the border ramp fraction per side (e.g. 2.5 / 31.4 = 0.0796).
 * Returns alpha in [0.0, 1.0]: 1.0 strictly inside the core, smooth cosine fade to 0.0 at edges. */
float stratos_foveal_feather_alpha(float u, float v, float feather_frac);

/* Convert feather angle in degrees + total inset FOV span in degrees to normalized border fraction. */
float stratos_feather_frac_from_deg(float feather_deg, float inset_fov_deg);

/* CPU reference evaluation of the SGSR v1 12-tap edge-directed spatial sharpen filter
 * (used for unit tests and shader parity checks). Inputs are linear luma/channel samples
 * around the target texel in a 4x4 grid (missing corners ignored, 12-tap cross/ring). */
float stratos_sgsr1_ref_filter(const float grid4x4[16], float fx, float fy, float sharpness);

/* GLES 3.0 shader sources fusing SGSR v1 (mode 1) or bilinear (mode 0) + raised-cosine feather. */
extern const char *STRATOS_QUAD_SGSR1_VS;
extern const char *STRATOS_QUAD_SGSR1_FS;

#ifdef ANDROID
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>

struct stratos_quad_sgsr1_prog {
    GLuint program;
    GLuint vao;
    GLint  u_src;
    GLint  u_rect;
    GLint  u_src_size;
    GLint  u_dst_size;
    GLint  u_mode;        /* 0 = bilinear, 1 = SGSR v1 */
    GLint  u_feather;     /* normalized border width [0..0.45], 0 = opaque alpha=1 */
    GLint  u_sharpness;   /* SGSR v1 edge sharpness (default 2.0) */
    GLint  u_opaque_eye;  /* 1 = force alpha=1 (peripheral layer over passthrough) */
};

int  stratos_quad_sgsr1_init(struct stratos_quad_sgsr1_prog *p);
void stratos_quad_sgsr1_destroy(struct stratos_quad_sgsr1_prog *p);

/* Executes single-pass fullscreen blit from src_tex (rect x,y,w,h) into bound FBO (dst_w x dst_h).
 * Preserves GL state. Returns 0 on success. */
int  stratos_quad_sgsr1_draw(const struct stratos_quad_sgsr1_prog *p,
                             GLuint src_tex,
                             int src_w, int src_h,
                             const int32_t rect[4],
                             int dst_w, int dst_h,
                             int mode,
                             float feather_frac,
                             float sharpness,
                             int opaque_eye);

/* Bidirectional pure-GPU EGL native fence helpers:
 * - wait_acquire_fd: queues GPU wait on container's acquire_sync_fd; always consumes/closes fd.
 * - export_release_fd: exports host GPU completion sync fd for WXR_DIRECT_V3_RELEASE; returns fd or -1. */
int  stratos_egl_wait_acquire_fd(EGLDisplay dpy, int acquire_fd);
int  stratos_egl_export_release_fd(EGLDisplay dpy);
#endif /* ANDROID */

#ifdef __cplusplus
}
#endif

#endif /* STRATOS_QUAD_SGSR1_H */
