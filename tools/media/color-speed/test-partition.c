/* Standalone partition test for the 1.26.1 progressive NV12 -> BGRA path.
 * Detect phase from GStreamer's own end-point pixels, without duplicating the
 * matrix or calling the SIMD candidate. No compressed data or plugin lookup. */
#define _GNU_SOURCE
#include <gst/video/video.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { W = 3840, H = 2160, N = W * H };

static void convert(const GstVideoInfo *in, const GstVideoInfo *out, GstVideoFrame *src,
                    GstVideoFrame *dst, guint threads)
{
    GstVideoConverter *c = gst_video_converter_new(
        in, out, gst_structure_new("cfg", GST_VIDEO_CONVERTER_OPT_THREADS, G_TYPE_UINT, threads, NULL));
    g_assert_nonnull(c);
    gst_video_converter_frame(c, src, dst);
    gst_video_converter_free(c);
}

static int classify(const uint8_t *ref, const uint8_t *test, int n, int alternating, int aligned)
{
    int step = (H + n - 1) / n, different = 0, rows = 0, first = -1, last = -1, unexpected = 0;
    for (int y = 0; y < H; y++) {
        int start = (y / step) * step;
        /* For an even nonzero start, the two samples in every pair have the same UV.
         * The top and bottom rows of the serial conversion are pure end points. */
        int mixed = aligned || !alternating || !start || (start & 1);
        int model = mixed ? y : ((y / 2) & 1 ? H - 1 : 0);
        const uint8_t *row = test + y * W * 4;
        if (memcmp(row, ref + model * W * 4, W * 4)) unexpected++;
        if (!memcmp(row, ref + y * W * 4, W * 4)) continue;
        if (!rows++) first = y;
        last = y;
        for (int i = 0; i < W * 4; i++) different += row[i] != ref[y * W * 4 + i];
    }
    printf("phase=%s input=%s threads=%d chunk=%d changed_rows=%d first=%d last=%d "
           "changed_bytes=%d unexplained_rows=%d\n",
           aligned ? "aligned" : "stock", alternating ? "vertical" : "horizontal",
           n, step, rows, first, last, different, unexpected);
    if (unexpected) return 1;
    if (aligned || !alternating) return different != 0;
    if (n == 8) return first != 270 || last != 2158 || rows != 1889 || different != 21761280;
    return different == 0;
}

int main(int argc, char **argv)
{
    int aligned = argc == 2 && !strcmp(argv[1], "--aligned-control");
    if (argc != 1 && !aligned) return 2;
    setenv("GST_PLUGIN_SYSTEM_PATH_1_0", "", 1);
    setenv("GST_PLUGIN_PATH_1_0", "", 1);
    setenv("GST_REGISTRY_1_0", "/dev/null", 1);
    setenv("GST_REGISTRY_UPDATE", "no", 1);
    unsetenv("GST_TRACERS");
    unsetenv("GST_DEBUG");
    unsetenv("GST_DEBUG_FILE");
    gst_init(NULL, NULL);
    if (g_get_num_processors() < 8) {
        fputs("Need 8 or more available CPUs for the 8-way reference\n", stderr);
        return 2;
    }
    GstVideoInfo in, out;
    g_assert_true(gst_video_info_set_format(&in, GST_VIDEO_FORMAT_NV12, W, H));
    g_assert_true(gst_video_info_set_format(&out, GST_VIDEO_FORMAT_BGRA, W, H));
    /* Use the unpack/pack tables from the same source build as the converter. */
    in.finfo = gst_video_format_get_info(GST_VIDEO_FORMAT_NV12);
    out.finfo = gst_video_format_get_info(GST_VIDEO_FORMAT_BGRA);
    in.chroma_site = GST_VIDEO_CHROMA_SITE_MPEG2;
    g_assert_true(gst_video_colorimetry_from_string(&in.colorimetry, "bt709"));
    g_assert_true(gst_video_colorimetry_from_string(&out.colorimetry, "sRGB"));
    GstBuffer *buf[3];
    GstVideoFrame img[3];
    for (int i = 0; i < 3; i++) {
        const GstVideoInfo *info = i ? &out : &in;
        buf[i] = gst_buffer_new_allocate(NULL, info->size, NULL);
        g_assert_true(gst_video_frame_map(&img[i], info, buf[i], GST_MAP_READWRITE));
        g_assert_cmpint(img[i].info.stride[0], ==, i ? W * 4 : W);
    }
    g_assert_cmpint(img[0].info.stride[1], ==, W);
    memset(img[0].data[0], 128, N);
    int failed = 0;
    for (int vertical = 0; vertical < 2; vertical++) {
        uint8_t *uv = img[0].data[1];
        for (int y = 0; y < H / 2; y++)
            for (int x = 0; x < W; x++) uv[y * W + x] = ((vertical ? y : x / 2) & 1) ? 240 : 16;
        convert(&in, &out, img, img + 1, 1);
        const int threads[] = {2, 4, 7, 8};
        for (guint i = 0; i < G_N_ELEMENTS(threads); i++) {
            convert(&in, &out, img, img + 2, threads[i]);
            failed |= classify(img[1].data[0], img[2].data[0], threads[i], vertical, aligned);
        }
    }
    for (int i = 0; i < 3; i++) {
        gst_video_frame_unmap(&img[i]);
        gst_buffer_unref(buf[i]);
    }
    gst_deinit();
    return failed;
}
