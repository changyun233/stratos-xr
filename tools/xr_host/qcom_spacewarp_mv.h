/*
 * qcom_spacewarp_mv.h — Stage B Opt-In Adreno 840 VK_QCOM_image_processing2
 * Block-Match Motion Vector Synthesizer for PICO XR_FB_space_warp.
 *
 * Activated strictly when STRATOS_XR_SPACEWARP=1 on host :vr_process.
 */
#ifndef STRATOS_QCOM_SPACEWARP_MV_H
#define STRATOS_QCOM_SPACEWARP_MV_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define STRATOS_QCOM_MAX_BM_WINDOW 32u

struct stratos_mv_gate_params {
    float max_ssd;          /* maximum acceptable block-match SSD error */
    float max_depth_delta;  /* maximum normalized depth discontinuity */
    float max_text_grad;    /* cockpit PFD/ND high-frequency gradient guard */
    uint32_t use_depth;     /* 0 = luma only, 1 = depth gated */
};

/* Pure-C mirror of qcom_blockmatch_mv.comp confidence gate (for host unit tests).
 * Returns 1 if raw_mv is trusted, 0 if zero-MV avionics fallback triggered. */
int stratos_mv_confidence_gate(const struct stratos_mv_gate_params *params,
                               float ssd,
                               float luma_grad,
                               float depth_cur,
                               float depth_prev,
                               float raw_dx,
                               float raw_dy,
                               float *out_dx,
                               float *out_dy);

/* Minimal mirror of XrCompositionLayerSpaceWarpInfoFB metadata for validation without requiring
 * vendor headers during pure-C tests. */
struct stratos_spacewarp_params {
    float near_z;
    float far_z;
    float min_depth;
    float max_depth;
    uint32_t mv_width;
    uint32_t mv_height;
    uint32_t enabled;
    uint32_t reserved;
};

/* Validates SpaceWarp invariants required by libpxrruntime.so (nearZ>0, farZ>0, nearZ!=farZ,
 * 0<=minDepth<=maxDepth<=1, non-zero MV extents). Returns 0 on valid, -1 on invalid. */
int stratos_spacewarp_validate_params(const struct stratos_spacewarp_params *p);

struct stratos_qcom_mv_ctx;

/* Returns 1 if STRATOS_XR_SPACEWARP=1 is set in the process environment. */
int stratos_qcom_mv_env_enabled(void);

/* Dynamically opens /system/lib64/libvulkan.so, verifies VK_QCOM_image_processing2
 * (textureBlockMatch2=1, maxBlockMatchWindow>=17), and creates compute pipeline from
 * qcom_blockmatch_mv_spv.h. Returns NULL if unsupported or disabled. */
struct stratos_qcom_mv_ctx *stratos_qcom_mv_create(uint32_t width, uint32_t height,
                                                   uint32_t block_size, uint32_t search_radius);
void stratos_qcom_mv_destroy(struct stratos_qcom_mv_ctx *ctx);
uint32_t stratos_qcom_mv_max_window(const struct stratos_qcom_mv_ctx *ctx);
uint32_t stratos_qcom_mv_ready(const struct stratos_qcom_mv_ctx *ctx);

#ifdef __cplusplus
}
#endif

#endif /* STRATOS_QCOM_SPACEWARP_MV_H */
