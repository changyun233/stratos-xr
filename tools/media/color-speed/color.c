/* Compare an Android SIMD candidate with both serial and threaded GstVideoConverter.
 * All inputs are generated raw planes. No plugin discovery or decoder needed. */
#define _GNU_SOURCE
#include <sys/resource.h>
#include <gst/video/video.h>
#include <stdio.h>
#include <time.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include "kernel.h"
static void fill(uint8_t *s, unsigned seed)
{
    for (int i = 0; i < N * 3 / 2; i++) {
        seed = seed * 1664525 + 1013904223;
        s[i] = seed >> 24;
    }
}
typedef struct {
    pthread_barrier_t ready, done;
    int threads, stop;
    uint8_t *s, *out;
} Pool;
typedef struct {
    Pool *p;
    int id;
} Task;
#define CHECK(x)                                                                                             \
    do {                                                                                                     \
        if (!(x)) {                                                                                          \
            fprintf(stderr, "FAIL check line %d\n", __LINE__);                                               \
            exit(2);                                                                                         \
        }                                                                                                    \
    } while (0)
static void barrier(pthread_barrier_t *b)
{
    int rc = pthread_barrier_wait(b);
    CHECK(rc == 0 || rc == PTHREAD_BARRIER_SERIAL_THREAD);
}
static void run_task(Task *t)
{
    Pool *p = t->p;
    /* Partition vertically interpolated pairs, never splitting a pair. */
    int groups = GROUPS;
    kernel(p->s, p->out, groups * t->id / p->threads, groups * (t->id + 1) / p->threads);
}
static void *worker(void *ctx)
{
    Task *t = ctx;
    for (;;) {
        barrier(&t->p->ready);
        if (t->p->stop)
            return NULL;
        run_task(t);
        barrier(&t->p->done);
    }
}
static void candidate(Task *t)
{
    barrier(&t->p->ready);
    run_task(t);
    barrier(&t->p->done);
}
static uint64_t ns(clockid_t id)
{
    struct timespec ts;
    CHECK(!clock_gettime(id, &ts));
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}
typedef struct {
    uint64_t wall, cpu;
} Time;
static void measure(int which, GstVideoConverter **gst, GstVideoFrame *src, GstVideoFrame *dst, Task *t,
                    Time *times)
{
    uint64_t cpu = ns(CLOCK_PROCESS_CPUTIME_ID), wall = ns(CLOCK_MONOTONIC);
    if (which == 2)
        candidate(t);
    else
        gst_video_converter_frame(gst[which], src, &dst[which]);
    times[which].wall += ns(CLOCK_MONOTONIC) - wall;
    times[which].cpu += ns(CLOCK_PROCESS_CPUTIME_ID) - cpu;
}
static int verify(const char *label, const uint8_t *ref, const uint8_t *out, int frame, int already)
{
    if (!memcmp(ref, out, N * 4))
        return 0;
    if (!already) {
        unsigned count = 0;
        int first = -1;
        for (int i = 0; i < N * 4; i++)
            if (ref[i] != out[i]) {
                if (first < 0)
                    first = i;
                ++count;
            }
        printf("mismatch pair=%s frame=%d differing_bytes=%u first_x=%d first_y=%d channel=%d\n", label,
               frame, count, first / 4 % W, first / (W * 4), first % 4);
    }
    return 1;
}

static int positive(const char *s, int limit)
{
    int n = 0;
    if (!s[0] || s[0] == '0')
        return 0;
    for (; *s; s++) {
        if (*s < '0' || *s > '9')
            return 0;
        n = n * 10 + *s - '0';
        if (n > limit)
            return 0;
    }
    return n;
}
static int ordered(const uint8_t *b, unsigned serial)
{
    for (int bit = 0; bit < 16; bit++)
        if ((b[4 * bit + 1] > 127) != ((serial >> bit) & 1) || b[4 * bit + 3] != 255)
            return 0;
    return 1;
}
int main(int argc, char **argv)
{
    int count, threads;
    if (argc != 3 || !(count = positive(argv[1], 1000)) || !(threads = positive(argv[2], 16))) {
        fprintf(stderr, "Usage: color-speed FRAMES(1..1000) THREADS(1..16)\n");
        return 2;
    }
    CHECK(!setenv("GST_PLUGIN_SYSTEM_PATH_1_0", "", 1));
    CHECK(!setenv("GST_PLUGIN_PATH_1_0", "", 1));
    CHECK(!setenv("GST_REGISTRY_1_0", "/dev/null", 1));
    CHECK(!setenv("GST_REGISTRY_FORK", "no", 1));
    CHECK(!setenv("GST_REGISTRY_UPDATE", "no", 1));
    CHECK(!unsetenv("GST_TRACERS"));
    CHECK(!unsetenv("GST_DEBUG"));
    CHECK(!unsetenv("GST_DEBUG_FILE"));
    gst_init(NULL, NULL);
    setvbuf(stdout, NULL, _IOLBF, 0);
    GstVideoInfo in, out;
    if (!gst_video_info_set_format(&in, GST_VIDEO_FORMAT_NV12, W, H) ||
        !gst_video_info_set_format(&out, GST_VIDEO_FORMAT_BGRA, W, H))
        return 2;
    in.chroma_site = GST_VIDEO_CHROMA_SITE_MPEG2;
    if (!gst_video_colorimetry_from_string(&in.colorimetry, "bt709") ||
        !gst_video_colorimetry_from_string(&out.colorimetry, "sRGB") ||
        in.colorimetry.range != GST_VIDEO_COLOR_RANGE_16_235 || in.size != N * 3 / 2 || out.size != N * 4)
        return 2;
    guint major, minor, micro, nano;
    gst_version(&major, &minor, &micro, &nano);
#ifdef __aarch64__
    const char *name = "neon";
#else
    const char *name = "scalar";
#endif
    printf("GST %u.%u.%u 3840x2160 NV12 BT709 limited mpeg2 -> BGRA sRGB frames=%d threads=%d candidate=%s\n",
           major, minor, micro, count, threads, name);
    GstVideoConverter *gst[2];
    GstBuffer *a = gst_buffer_new_allocate(NULL, in.size, NULL), *b[2];
    GstVideoFrame src, dst[2];
    CHECK(a && gst_video_frame_map(&src, &in, a, GST_MAP_READWRITE));
    CHECK(src.info.stride[0] == W && src.info.stride[1] == W && src.data[1] == (uint8_t *)src.data[0] + N);
    for (int i = 0; i < 2; i++) {
        gst[i] = gst_video_converter_new(&in, &out,
                                         gst_structure_new("cfg", GST_VIDEO_CONVERTER_OPT_THREADS,
                                                           G_TYPE_UINT, (guint)(i ? threads : 1), NULL));
        CHECK(gst[i]);
        b[i] = gst_buffer_new_allocate(NULL, out.size, NULL);
        CHECK(b[i] && gst_video_frame_map(&dst[i], &out, b[i], GST_MAP_READWRITE));
        CHECK(dst[i].info.stride[0] == W * 4);
    }
    Pool pool = {.threads = threads, .s = src.data[0], .out = g_try_malloc(out.size)};
    CHECK(pool.out);
    CHECK(!pthread_barrier_init(&pool.ready, NULL, threads));
    CHECK(!pthread_barrier_init(&pool.done, NULL, threads));
    Task tasks[16];
    pthread_t workers[16];
    for (int i = 0; i < threads; i++) {
        tasks[i] = (Task){&pool, i};
        if (i)
            CHECK(!pthread_create(&workers[i], NULL, worker, &tasks[i]));
    }
    Time times[3] = {{0}};
    int diff[3] = {0};
    int wrong_order = 0;
    for (int i = -3; i < count; i++) {
        unsigned serial = (unsigned)(i + 3);
        fill(pool.s, serial + 1);
        if (i == -3) {
            memset(pool.s, 128, N * 3 / 2);
            for (int row = 0; row < H / 2; row++)
                memset(pool.s + N + row * W, row & 1 ? 240 : 16, W);
        }
        if (i == -2) {
            for (int j = 0; j < N; j++)
                pool.s[j] = (uint8_t)(16 + pool.s[j] % 220);
            for (int j = N; j < N * 3 / 2; j++)
                pool.s[j] = (uint8_t)(16 + pool.s[j] % 225);
        }
        /* Distinct frame tags; conversion returns synchronously before re-use. */
        for (int bit = 0; bit < 16; bit++) {
            pool.s[bit] = (serial >> bit) & 1 ? 235 : 16;
            pool.s[N + bit] = 128;
        }
        pool.s[N + 16] = pool.s[N + 17] = 128;
        if (!i)
            memset(times, 0, sizeof(times));
        for (int j = 0; j < 3; j++)
            measure((j + serial) % 3, gst, &src, dst, tasks, times);
        if (!ordered(dst[0].data[0], serial) || !ordered(dst[1].data[0], serial) ||
            !ordered(pool.out, serial))
            ++wrong_order;
        diff[0] += verify("gst1-gstN", dst[0].data[0], dst[1].data[0], i, diff[0]);
        diff[1] += verify("gst1-candidate", dst[0].data[0], pool.out, i, diff[1]);
        diff[2] += verify("gstN-candidate", dst[1].data[0], pool.out, i, diff[2]);
        if (i == -1)
            printf("warmup differences gst1_vs_gstN=%d gst1_vs_candidate=%d gstN_vs_candidate=%d\n", diff[0],
                   diff[1], diff[2]);
    }
    for (int j = 0; j < 3; j++)
        printf("mode=%s threads=%d frames=%d wall_ms/frame=%.3f cpu_ms/frame=%.3f\n", j == 2 ? name : "gst",
               j ? threads : 1, count, times[j].wall / 1e6 / count, times[j].cpu / 1e6 / count);
    pool.stop = 1;
    barrier(&pool.ready);
    for (int i = 1; i < threads; i++)
        CHECK(!pthread_join(workers[i], NULL));
    CHECK(!pthread_barrier_destroy(&pool.ready));
    CHECK(!pthread_barrier_destroy(&pool.done));
    g_free(pool.out);
    gst_video_frame_unmap(&src);
    gst_buffer_unref(a);
    for (int i = 0; i < 2; i++) {
        gst_video_frame_unmap(&dst[i]);
        gst_buffer_unref(b[i]);
        gst_video_converter_free(gst[i]);
    }
    gst_deinit();
    struct rusage usage;
    long peak = getrusage(RUSAGE_SELF, &usage) == 0 ? (long)usage.ru_maxrss : -1;
    printf("frame_storage_bytes=%d peak_rss_kib=%ld order_errors=%d\n", N * 3 / 2 + 3 * N * 4, peak,
           wrong_order);
    int ok = !wrong_order && !diff[0] && !diff[1] && !diff[2];
    printf("%s frames_checked=%d gst1_vs_gstN=%d gst1_vs_candidate=%d gstN_vs_candidate=%d\n",
           ok ? "PASS" : "FAIL", count + 3, diff[0], diff[1], diff[2]);
    return ok ? 0 : 1;
}
