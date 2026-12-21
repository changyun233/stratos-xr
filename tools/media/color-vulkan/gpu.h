#ifndef STRATOS_COLOR_VULKAN_GPU_H
#define STRATOS_COLOR_VULKAN_GPU_H

#include <stdint.h>

#ifdef STRATOS_GPU_BENCH
#include <vulkan/vulkan.h>
#endif

#ifdef __cplusplus
extern "C" {
#endif

enum { STRATOS_GPU_WIDTH = 3840, STRATOS_GPU_HEIGHT = 2160 };
typedef struct StratosGpu StratosGpu;

/* Returns NULL if a supported Vulkan device or its resources are unavailable. */
StratosGpu *stratos_gpu_new(void);

/* Convert progressive BT.709 limited-range NV12 with MPEG-2 chroma siting to BGRA8.
 * Strides are in bytes and must cover each plane's active row. The Y and BGRA
 * planes have 2160 rows and the interleaved UV plane has 1080. Output padding is
 * untouched. Returns 1 on success or 0 on failure. Concurrent conversions on
 * one context are rejected. A Vulkan failure disables the context. */
int stratos_gpu_convert(StratosGpu *gpu, const uint8_t *y, int ys,
                        const uint8_t *uv, int uvs, uint8_t *bgra, int bs);

/* Call after all users of the context finish. NULL is accepted. After a wait
 * failure, free makes one additional bounded wait. If completion or device
 * loss still cannot be confirmed, the GPU resources stay alive until process
 * exit and subsequent stratos_gpu_new calls fail in this module. */
void stratos_gpu_free(StratosGpu *gpu);

#ifdef STRATOS_GPU_BENCH
typedef struct {
    VkPhysicalDeviceProperties properties;
    uint32_t family, timestamp_bits;
    VkMemoryPropertyFlags src_memory_flags, dst_memory_flags;
    uint64_t allocation_bytes;
} StratosGpuProbeInfo;

typedef enum {
    STRATOS_GPU_UPLOAD, STRATOS_GPU_SUBMIT, STRATOS_GPU_READBACK, STRATOS_GPU_COMPLETE,
    STRATOS_GPU_BOUNDARIES,
} StratosGpuBoundary;

typedef void (*StratosGpuProbeClock)(void *user, StratosGpuBoundary boundary);

/* Benchmark instrumentation is used only between conversions. */
StratosGpuProbeInfo stratos_gpu_probe_info(const StratosGpu *gpu);
void stratos_gpu_probe_clock(StratosGpu *gpu, StratosGpuProbeClock clock, void *user);
int stratos_gpu_probe_dispatch_ns(StratosGpu *gpu, double *ns);
#endif

#ifdef __cplusplus
}
#endif

#endif
