/* Exercise a single explicit videoconvert plugin with generated raw frames. */
#define _POSIX_C_SOURCE 200809L
#include <gst/video/gstvideofilter.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

/* Use the verified scalar, single-thread reference on both host and AArch64. */
#define TEST_NEON 1
#include "../color-speed/kernel.h"
#undef TEST_NEON

typedef struct {
    guint64 wall_ns, cpu_ns;
} Timing;

static gboolean read_timing(Timing *timing)
{
    struct timespec wall, cpu;
    if (clock_gettime(CLOCK_MONOTONIC, &wall) || clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &cpu))
        return FALSE;
    timing->wall_ns = (guint64)wall.tv_sec * GST_SECOND + (guint64)wall.tv_nsec;
    timing->cpu_ns = (guint64)cpu.tv_sec * GST_SECOND + (guint64)cpu.tv_nsec;
    return TRUE;
}

static gboolean add_timing(Timing *total, const Timing *begin)
{
    Timing end;
    if (!read_timing(&end))
        return FALSE;
    total->wall_ns += end.wall_ns - begin->wall_ns;
    total->cpu_ns += end.cpu_ns - begin->cpu_ns;
    return TRUE;
}

static guint frame_count(const gchar *text)
{
    guint count = 0;
    for (; *text; ++text) {
        if (*text < '0' || *text > '9')
            return 0;
        guint digit = (guint)(*text - '0');
        if (count > (G_MAXUINT - digit) / 10)
            return 0;
        count = count * 10 + digit;
    }
    return count;
}

static gboolean isolate_plugins(void)
{
    const gchar *const paths[] = {
        "GST_PLUGIN_PATH", "GST_PLUGIN_PATH_1_0",
        "GST_PLUGIN_SYSTEM_PATH", "GST_PLUGIN_SYSTEM_PATH_1_0",
    };
    for (guint i = 0; i < G_N_ELEMENTS(paths); ++i)
        if (!g_setenv(paths[i], "", TRUE))
            return FALSE;
    g_unsetenv("GST_TRACERS");
    g_unsetenv("GST_DEBUG");
    g_unsetenv("GST_DEBUG_FILE");
    return g_setenv("GST_REGISTRY", "/dev/null", TRUE)
        && g_setenv("GST_REGISTRY_1_0", "/dev/null", TRUE)
        && g_setenv("GST_REGISTRY_UPDATE", "no", TRUE)
        && g_setenv("GST_REGISTRY_FORK", "no", TRUE);
}

static void fill(guint8 *pixels, guint frame)
{
    static const guint8 edge_values[] = {0, 15, 16, 17, 127, 128, 129, 234, 235, 236, 240, 241, 255};
    if (frame == 0) {
        /* Horizontal and vertical jumps, including the first/last rows and right chroma pair. */
        for (guint y = 0; y < H; ++y)
            for (guint x = 0; x < W; ++x)
                pixels[y * W + x] = edge_values[(3 * y + x) % G_N_ELEMENTS(edge_values)];
        for (guint y = 0; y < H / 2; ++y)
            for (guint x = 0; x < W; x += 2) {
                guint pair = x / 2;
                guint8 *uv = pixels + N + y * W + x;
                uv[0] = edge_values[(5 * (y & 1) + pair) % G_N_ELEMENTS(edge_values)];
                uv[1] = edge_values[(7 * (y & 1) + 2 * pair + (y == H / 2 - 1)) % G_N_ELEMENTS(edge_values)];
            }
    } else {
        guint32 seed = (guint32)frame;
        for (guint i = 0; i < N * 3 / 2; ++i) {
            seed = seed * UINT32_C(1664525) + UINT32_C(1013904223);
            guint8 value = (guint8)(seed >> 24);
            pixels[i] = frame & 1 ? (guint8)(16 + value % (i < N ? 220 : 225)) : value;
        }
    }
    /* A frame tag with neutral chroma exercises buffer reuse and output ordering. */
    for (guint bit = 0; bit < 32; ++bit)
        pixels[bit] = (frame >> bit) & 1 ? 235 : 16;
    memset(pixels + N, 128, 34);
}

static gboolean property(GObject *object, const gchar *name, GType type, GParamFlags access)
{
    GParamSpec *spec = g_object_class_find_property(G_OBJECT_GET_CLASS(object), name);
    return spec && G_PARAM_SPEC_VALUE_TYPE(spec) == type && (spec->flags & access) == access;
}

static void print_timing(const char *label, const Timing *timing, guint frames)
{
    printf("%s wall_ms/frame=%.3f cpu_ms/frame=%.3f\n", label,
           (double)timing->wall_ns / GST_MSECOND / frames,
           (double)timing->cpu_ns / GST_MSECOND / frames);
}

#define REQUIRE(condition, ...)     \
    do {                            \
        if (!(condition)) {         \
            fputs("FAIL ", stderr); \
            fprintf(stderr, __VA_ARGS__); \
            fputc('\n', stderr);   \
            goto cleanup;           \
        }                           \
    } while (0)

int main(int argc, char **argv)
{
    guint frames = 10, requested_threads = 0;
    if (argc < 2 || argc > 4 || !g_path_is_absolute(argv[1]) ||
        (argc >= 3 && !(frames = frame_count(argv[2]))) ||
        (argc == 4 && strcmp(argv[3], "0") && strcmp(argv[3], "1"))) {
        fprintf(stderr, "Usage: %s /absolute/path/libgstvideoconvertscale.so [frames=10] [threads=0|1]\n", argv[0]);
        return 2;
    }
    if (argc == 4)
        requested_threads = (guint)(argv[3][0] - '0');

#ifdef __aarch64__
    (void)kernel; /* The SIMD implementation in the same header is not the oracle. */
#endif
    int result = 2;
    GError *error = NULL;
    gboolean initialized = FALSE, input_mapped = FALSE, output_mapped = FALSE, reference_mapped = FALSE;
    GstPlugin *plugin = NULL, *owner = NULL;
    GstElementFactory *factory = NULL;
    GstElement *element = NULL;
    GstStructure *config = NULL;
    GstCaps *in_caps = NULL, *out_caps = NULL;
    GstBuffer *in_buffer = NULL, *out_buffer = NULL, *reference_buffer = NULL;
    GstVideoConverter *reference_converter = NULL;
    GstVideoInfo in, out;
    GstVideoFrame input = {0}, output = {0}, reference_output = {0};
    Timing setup_time = {0}, transform_time = {0}, reference_time = {0}, compare_time = {0};
    Timing begin;

    REQUIRE(isolate_plugins(), "cannot isolate the GStreamer plugin search");
    initialized = gst_init_check(NULL, NULL, &error);
    REQUIRE(initialized, "gst_init: %s", error ? error->message : "failed");
    plugin = gst_plugin_load_file(argv[1], &error);
    REQUIRE(plugin, "explicit plugin load: %s", error ? error->message : "failed");
    factory = gst_element_factory_find("videoconvert");
    REQUIRE(factory, "explicit plugin did not register videoconvert");
    owner = gst_plugin_feature_get_plugin(GST_PLUGIN_FEATURE(factory));
    REQUIRE(owner == plugin, "videoconvert factory belongs to a different plugin");
    element = gst_element_factory_create(factory, NULL);
    REQUIRE(element && GST_IS_VIDEO_FILTER(element), "videoconvert is not a GstVideoFilter");

    GstVideoFilter *filter = GST_VIDEO_FILTER(element);
    GstVideoFilterClass *filter_class = GST_VIDEO_FILTER_GET_CLASS(filter);
    GstBaseTransformClass *base_class = GST_BASE_TRANSFORM_GET_CLASS(filter);
    GObject *object = G_OBJECT(element);
    REQUIRE(filter_class->set_info && filter_class->transform_frame && base_class->set_caps,
            "required caps and frame callbacks are missing");
    REQUIRE(property(object, "stratos-gpu-frames", G_TYPE_UINT64, G_PARAM_READABLE),
            "stratos-gpu-frames must be a readable guint64 property");
    REQUIRE(property(object, "n-threads", G_TYPE_UINT, G_PARAM_READWRITE) &&
            property(object, "converter-config", GST_TYPE_STRUCTURE, G_PARAM_READABLE),
            "videoconvert configuration properties have unexpected types");
    guint cpus = g_get_num_processors(), threads = G_MAXUINT;
    REQUIRE(requested_threads == 1 || cpus == 8, "threads=0 requires exactly 8 GLib-visible CPUs (got %u)", cpus);
    guint64 gpu_frames = G_MAXUINT64;
    g_object_set(object, "n-threads", requested_threads, NULL);
    /* Keep the new element's NULL config. Setting the boxed property can trigger a reconfigure. */
    g_object_get(object, "n-threads", &threads, "converter-config", &config,
                 "stratos-gpu-frames", &gpu_frames, NULL);
    REQUIRE(threads == requested_threads && !config && gpu_frames == 0,
            "expected threads=%u, NULL config and zero initial GPU frames", requested_threads);

    REQUIRE(gst_video_info_set_format(&in, GST_VIDEO_FORMAT_NV12, W, H) &&
            gst_video_info_set_format(&out, GST_VIDEO_FORMAT_BGRA, W, H), "cannot describe the raw video formats");
    in.chroma_site = GST_VIDEO_CHROMA_SITE_MPEG2;
    in.colorimetry = (GstVideoColorimetry){GST_VIDEO_COLOR_RANGE_16_235, GST_VIDEO_COLOR_MATRIX_BT709,
                                        GST_VIDEO_TRANSFER_BT709, GST_VIDEO_COLOR_PRIMARIES_BT709};
    out.chroma_site = GST_VIDEO_CHROMA_SITE_UNKNOWN;
    out.colorimetry = (GstVideoColorimetry){GST_VIDEO_COLOR_RANGE_0_255, GST_VIDEO_COLOR_MATRIX_RGB,
                                         GST_VIDEO_TRANSFER_SRGB, GST_VIDEO_COLOR_PRIMARIES_BT709};
    in_caps = gst_video_info_to_caps(&in);
    out_caps = gst_video_info_to_caps(&out);
    REQUIRE(in_caps && out_caps, "cannot create the raw video caps");
    REQUIRE(read_timing(&begin), "cannot read setup clock");
    /* GstVideoFilter's set_caps calls set_info and saves the negotiated infos. */
    REQUIRE(base_class->set_caps(GST_BASE_TRANSFORM(filter), in_caps, out_caps), "videoconvert caps negotiation failed");
    REQUIRE(add_timing(&setup_time, &begin), "cannot read setup clock");
    REQUIRE(filter->in_info.chroma_site == in.chroma_site && filter->out_info.chroma_site == out.chroma_site &&
            gst_video_colorimetry_is_equal(&filter->in_info.colorimetry, &in.colorimetry) &&
            gst_video_colorimetry_is_equal(&filter->out_info.colorimetry, &out.colorimetry),
            "negotiated chroma position or colorimetry differs from the fixture");
    REQUIRE(GST_VIDEO_INFO_SIZE(&filter->in_info) == N * 3 / 2 &&
            GST_VIDEO_INFO_SIZE(&filter->out_info) == N * 4, "expected compact NV12 and BGRA buffers");
    if (requested_threads == 0) {
        reference_converter = gst_video_converter_new(&filter->in_info, &filter->out_info,
            gst_structure_new("reference", GST_VIDEO_CONVERTER_OPT_THREADS, G_TYPE_UINT, requested_threads, NULL));
        REQUIRE(reference_converter, "cannot initialize an independent GstVideoConverter with auto threads");
    }
    in_buffer = gst_buffer_new_allocate(NULL, in.size, NULL);
    out_buffer = gst_buffer_new_allocate(NULL, out.size, NULL);
    reference_buffer = gst_buffer_new_allocate(NULL, out.size, NULL);
    REQUIRE(in_buffer && out_buffer && reference_buffer, "cannot allocate raw video buffers");
    input_mapped = gst_video_frame_map(&input, &filter->in_info, in_buffer, GST_MAP_READWRITE);
    output_mapped = gst_video_frame_map(&output, &filter->out_info, out_buffer, GST_MAP_READWRITE);
    reference_mapped = gst_video_frame_map(&reference_output, &filter->out_info, reference_buffer, GST_MAP_READWRITE);
    REQUIRE(input_mapped && output_mapped && reference_mapped, "cannot map raw video buffers");
    guint8 *src = GST_VIDEO_FRAME_PLANE_DATA(&input, 0);
    guint8 *dst = GST_VIDEO_FRAME_PLANE_DATA(&output, 0);
    guint8 *expected = GST_VIDEO_FRAME_PLANE_DATA(&reference_output, 0);
    REQUIRE(GST_VIDEO_FRAME_PLANE_STRIDE(&input, 0) == W && GST_VIDEO_FRAME_PLANE_STRIDE(&input, 1) == W &&
            GST_VIDEO_FRAME_PLANE_DATA(&input, 1) == src + N && GST_VIDEO_FRAME_PLANE_STRIDE(&output, 0) == 4 * W &&
            GST_VIDEO_FRAME_PLANE_STRIDE(&reference_output, 0) == 4 * W,
            "expected the reference kernel's compact plane layout");

    guint major, minor, micro, nano;
    gst_version(&major, &minor, &micro, &nano);
    printf("GST %u.%u.%u.%u threads=%u cpus=%u reference=%s\n",
           major, minor, micro, nano, threads, cpus, reference_converter ? "gstvideo_auto_8" : "scalar_single");
    fflush(stdout);
    result = 1;
    for (guint i = 0; i < frames; ++i) {
        fill(src, i);
        memset(dst, 0x5a, out.size);

        REQUIRE(read_timing(&begin), "cannot read reference clock");
        if (reference_converter)
            gst_video_converter_frame(reference_converter, &input, &reference_output);
        else
            reference(src, expected, 0, GROUPS);
        REQUIRE(add_timing(&reference_time, &begin), "cannot read reference clock");

        REQUIRE(read_timing(&begin), "cannot read transform clock");
        GstFlowReturn flow = filter_class->transform_frame(filter, &input, &output);
        REQUIRE(add_timing(&transform_time, &begin), "cannot read transform clock");
        REQUIRE(flow == GST_FLOW_OK, "frame %u returned %s", i, gst_flow_get_name(flow));
        g_object_get(object, "stratos-gpu-frames", &gpu_frames, NULL);
        REQUIRE(gpu_frames == (guint64)i + 1, "frame %u GPU count=%" G_GUINT64_FORMAT ", expected=%" G_GUINT64_FORMAT,
                i, gpu_frames, (guint64)i + 1);

        REQUIRE(read_timing(&begin), "cannot read comparison clock");
        int mismatch = memcmp(dst, expected, out.size);
        REQUIRE(add_timing(&compare_time, &begin), "cannot read comparison clock");
        if (mismatch) {
            gsize byte = 0;
            while (byte < out.size && dst[byte] == expected[byte])
                ++byte;
            if (byte < out.size)
                fprintf(stderr, "FAIL frame=%u pixel=(%zu,%zu) channel=%c expected=%u got=%u\n",
                        i, byte / 4 % W, byte / 4 / W, "BGRA"[byte % 4], (guint)expected[byte], (guint)dst[byte]);
            goto cleanup;
        }
    }
    printf("PASS %ux%u NV12(2,3,5,1 site=2) -> BGRA(1,1,7,1 site=0) frames=%u gpu_frames=%" G_GUINT64_FORMAT "\n",
           (guint)W, (guint)H, frames, gpu_frames);
    printf("caps_setup wall_ms=%.3f cpu_ms=%.3f\n", (double)setup_time.wall_ns / GST_MSECOND,
           (double)setup_time.cpu_ns / GST_MSECOND);
    print_timing("transform_only", &transform_time, frames);
    print_timing("reference_only", &reference_time, frames);
    print_timing("byte_compare_only", &compare_time, frames);
    result = 0;

cleanup:
    if (reference_mapped)
        gst_video_frame_unmap(&reference_output);
    if (output_mapped)
        gst_video_frame_unmap(&output);
    if (input_mapped)
        gst_video_frame_unmap(&input);
    if (out_buffer)
        gst_buffer_unref(out_buffer);
    if (in_buffer)
        gst_buffer_unref(in_buffer);
    if (reference_buffer)
        gst_buffer_unref(reference_buffer);
    if (reference_converter)
        gst_video_converter_free(reference_converter);
    if (out_caps)
        gst_caps_unref(out_caps);
    if (in_caps)
        gst_caps_unref(in_caps);
    if (config)
        gst_structure_free(config);
    if (element)
        gst_object_unref(element);
    if (factory)
        gst_object_unref(factory);
    if (owner)
        gst_object_unref(owner);
    if (plugin)
        gst_object_unref(plugin);
    g_clear_error(&error);
    if (initialized)
        gst_deinit();
    return result;
}
