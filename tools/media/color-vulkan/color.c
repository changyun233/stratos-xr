/* Android API 28. Private synthetic raw planes, one frame in flight. */
#define _POSIX_C_SOURCE 200809L
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include "../color-speed/kernel.h"
#include "fixture.h"
#include "gpu.h"

enum { OUTPUT_BYTES = 4 * N };
_Static_assert((int)STRATOS_GPU_WIDTH == (int)W && (int)STRATOS_GPU_HEIGHT == (int)H,
               "The GPU dimensions must match the reference and fixture");

typedef struct { uint64_t wall, cpu; } Time;
typedef struct {
    Time points[STRATOS_GPU_BOUNDARIES];
    int valid;
} ProbeTimers;

static int ns(clockid_t clock, uint64_t *value)
{
    struct timespec t;
    if (clock_gettime(clock, &t)) return 0;
    *value = (uint64_t)t.tv_sec * 1000000000 + (uint64_t)t.tv_nsec;
    return 1;
}
static int stamp(Time *point)
{
    return ns(CLOCK_MONOTONIC, &point->wall) && ns(CLOCK_PROCESS_CPUTIME_ID, &point->cpu);
}
static void add(Time *total, Time a, Time b) { total->cpu += b.cpu - a.cpu; total->wall += b.wall - a.wall; }

static void probe_clock(void *user, StratosGpuBoundary boundary)
{
    ProbeTimers *timers = user;
    timers->valid &= stamp(&timers->points[boundary]);
}

static void print_gpu(const StratosGpuProbeInfo *info)
{
    const VkPhysicalDeviceProperties *props = &info->properties;
    printf("gpu=%s vendor=0x%x device=0x%x driver=0x%x api=0x%x queue=%u timestamp_bits=%u "
           "src_memory_flags=0x%x dst_memory_flags=0x%x host_bytes=%u vk_allocation_bytes=%" PRIu64 "\n",
           props->deviceName, props->vendorID, props->deviceID, props->driverVersion, props->apiVersion,
           info->family, info->timestamp_bits, info->src_memory_flags, info->dst_memory_flags,
           2u * OUTPUT_BYTES, info->allocation_bytes);
}

int main(int argc, char **argv)
{
    if (argc != 2 || !argv[1][0] || argv[1][0]=='0' || strlen(argv[1]) > 4 ||
        strspn(argv[1], "0123456789") != strlen(argv[1]) || atoi(argv[1]) > 1000) {
        fputs("Usage: color-vulkan FRAMES(1..1000)\n", stderr);
        return 2;
    }
    const unsigned frames = (unsigned)atoi(argv[1]);
    setvbuf(stdout, NULL, _IOLBF, 0);
    StratosGpu *gpu = stratos_gpu_new();
    if (!gpu) {
        fputs("FAIL Vulkan setup for a Qualcomm Adreno integrated GPU\n", stderr);
        return 2;
    }
    StratosGpuProbeInfo info = stratos_gpu_probe_info(gpu);
    print_gpu(&info);
    uint8_t *host = malloc(OUTPUT_BYTES), *expected = malloc(OUTPUT_BYTES);
    if (!host || !expected) {
        fputs("FAIL host buffers\n", stderr);
        free(host);
        free(expected);
        stratos_gpu_free(gpu);
        return 2;
    }
    enum { REF, UPLOAD, RUN, READBACK, TOTAL, METRICS };
    Time totals[METRICS] = {{0}};
    double gpu_ns = 0;
    ProbeTimers timers;
    stratos_gpu_probe_clock(gpu, probe_clock, &timers);
    int result = 0;
    for (unsigned i = 0; i < frames + 3; ++i) {
        fill_frame(host, i);
        Time a, b;
        if (!stamp(&a)) {
            fputs("FAIL reference clock\n", stderr);
            result = 2;
            break;
        }
        kernel(host, expected, 0, GROUPS);
        if (!stamp(&b)) {
            fputs("FAIL reference clock\n", stderr);
            result = 2;
            break;
        }
        timers.valid = 1;
        if (!stratos_gpu_convert(gpu, host, W, host + N, W, host, W * 4) || !timers.valid) {
            fprintf(stderr, "FAIL Vulkan conversion or clock at frame=%u\n", i);
            result = 2;
            break;
        }
        if (i >= 3) {
            Time upload = timers.points[STRATOS_GPU_UPLOAD];
            Time submit = timers.points[STRATOS_GPU_SUBMIT];
            Time readback = timers.points[STRATOS_GPU_READBACK];
            Time complete = timers.points[STRATOS_GPU_COMPLETE];
            add(&totals[REF], a, b);
            add(&totals[UPLOAD], upload, submit);
            add(&totals[RUN], submit, readback);
            add(&totals[READBACK], readback, complete);
            add(&totals[TOTAL], upload, complete);
            if (info.timestamp_bits) {
                double dispatch;
                if (!stratos_gpu_probe_dispatch_ns(gpu, &dispatch)) {
                    fprintf(stderr, "FAIL Vulkan timestamp at frame=%u\n", i);
                    result = 2;
                    break;
                }
                gpu_ns += dispatch;
            }
        }
        if (memcmp(host, expected, OUTPUT_BYTES)) {
            size_t at = 0;
            while (host[at] == expected[at]) ++at;
            fprintf(stderr, "FAIL frame=%u x=%zu y=%zu channel=%zu expected=%u actual=%u\n",
                    i, at/4%W, at/(W*4), at%4, expected[at], host[at]);
            result = 1;
            break;
        }
    }
    if (!result) {
        const char *labels[] = {"neon_reference","cpu_upload_flush","submit_wait","invalidate_cpu_readback","end_to_end"};
        for (unsigned j=0; j<METRICS; ++j)
            printf("mode=%s frames=%u wall_ms/frame=%.4f cpu_ms/frame=%.4f\n", labels[j], frames,
                   totals[j].wall / (1e6 * frames), totals[j].cpu / (1e6 * frames));
        if (info.timestamp_bits) printf("gpu_dispatch_ms/frame=%.4f\n", gpu_ns / (1e6 * frames));
        else puts("gpu_dispatch_ms/frame=unavailable");
        struct rusage usage;
        printf("PASS full_frames_checked=%u bytes_per_frame=%u peak_rss_kib=%ld\n", frames+3, OUTPUT_BYTES,
               getrusage(RUSAGE_SELF, &usage) ? -1L : (long)usage.ru_maxrss);
    }
    free(host);
    free(expected);
    stratos_gpu_free(gpu);
    return result;
}
