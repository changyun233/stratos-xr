#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

echo "=== 1. Verify patches/gstreamer/stratos-boot-freeze.patch applies cleanly ==="
mkdir -p "$work/src/tools/media"
cp tools/media/gststratos.c "$work/src/tools/media/"
patch --batch --forward --fuzz=0 -d "$work/src" -p1 < patches/gstreamer/stratos-boot-freeze.patch

echo "=== 2. Compile patched gststratos.c with mock hardware codec + GstHarness ==="
pkgs=(gstreamer-1.0 gstreamer-video-1.0 gstreamer-check-1.0)
cflags=$(pkg-config --cflags "${pkgs[@]}")
libs=$(pkg-config --libs "${pkgs[@]}")

cat > "$work/test_freeze_patched.c" <<'EOF'
#include <gst/check/gstharness.h>
#include <stdio.h>
#include <string.h>
#include "gststratos.c"

struct StratosCodec {
    gint64 pts[16];
    guint n;
    gboolean eos;
};
static guint g_opens, g_closes, g_pushes;
static guint8 g_y[3840 * 2160], g_uv[3840 * 1080];
static gboolean g_reorder;

StratosCodec *stratos_codec_create(int w, int h, const uint8_t *csd, size_t n, char *err, size_t sz) {
    (void)w; (void)h; (void)csd; (void)n; (void)err; (void)sz;
    g_opens++;
    return g_new0(StratosCodec, 1);
}
const char *stratos_codec_name(const StratosCodec *c) { (void)c; return "c2.qti.avc.mock"; }
const char *stratos_codec_error(const StratosCodec *c) { (void)c; return "mock"; }
void stratos_codec_destroy(StratosCodec *c) { g_closes++; g_free(c); }
int stratos_codec_push(StratosCodec *c, const uint8_t *au, size_t n, int64_t pts, int64_t wait) {
    (void)au; (void)n; (void)wait;
    g_assert_cmpuint(c->n, <, G_N_ELEMENTS(c->pts));
    c->pts[c->n++] = pts;
    g_pushes++;
    return STRATOS_OK;
}
int stratos_codec_drain(StratosCodec *c, int64_t wait) { (void)wait; c->eos = TRUE; return STRATOS_OK; }
int stratos_codec_pull(StratosCodec *c, StratosFrame *out, int64_t wait) {
    (void)wait;
    if (g_reorder && !c->eos && c->n < 3) return STRATOS_AGAIN;
    if (!c->n) return c->eos ? STRATOS_EOS : STRATOS_AGAIN;
    guint best = 0;
    for (guint i = 1; i < c->n; i++) if (c->pts[i] < c->pts[best]) best = i;
    out->pts_us = c->pts[best];
    c->pts[best] = c->pts[--c->n];
    out->width = 3840; out->height = 2160; out->format = STRATOS_NV12;
    out->data[0] = g_y; out->data[1] = g_uv;
    out->stride[0] = 3840; out->stride[1] = 3840;
    out->color_range = 2; out->color_standard = 1; out->color_transfer = 3;
    return STRATOS_OK;
}

static GstBuffer *au(GstCaps *cc, const guint8 *data, gsize sz, guint64 pts, guint64 dur) {
    GstBuffer *b = gst_buffer_new_allocate(NULL, sz, NULL);
    gst_buffer_fill(b, 0, data, sz);
    GST_BUFFER_PTS(b) = pts;
    GST_BUFFER_DURATION(b) = dur;
    gst_buffer_add_reference_timestamp_meta(b, cc, pts, dur);
    return b;
}

int main(int argc, char **argv) {
    static const guint8 sps_pps[] = {0,0,1,0x67,0x42,0,0,1,0x68,0x42};
    static const guint8 idr[] = {0,0,1,0x65,0xaa};
    const guint64 dur = 33333333ULL;
    gst_init(&argc, &argv);
    memset(g_y, 0x42, sizeof(g_y));
    memset(g_uv, 0x84, sizeof(g_uv));
    GstCaps *cc = gst_caps_new_empty_simple("timestamp/wine");

    /* Progressive 4K freeze: 20 frames -> 1 hw decode, all memory blocks RO on reused frames */
    g_setenv("STRATOS_BOOT_VIDEO_FREEZE", "1", TRUE);
    g_opens = g_closes = g_pushes = 0; g_reorder = FALSE;
    GstHarness *h = gst_harness_new_with_element(g_object_new(gst_stratos_get_type(), NULL), "sink", "src");
    gst_harness_set_src_caps_str(h, "video/x-h264,stream-format=byte-stream,alignment=au,width=3840,height=2160,framerate=30/1");
    g_assert_cmpint(gst_harness_push(h, au(cc, sps_pps, sizeof(sps_pps), 0, dur)), ==, GST_FLOW_OK);
    for (guint i = 0; i < 20; i++)
        g_assert_cmpint(gst_harness_push(h, au(cc, idr, sizeof(idr), i * dur, dur)), ==, GST_FLOW_OK);
    g_assert_true(gst_harness_push_event(h, gst_event_new_eos()));
    g_assert_cmpuint(gst_harness_buffers_received(h), ==, 20);
    g_assert_cmpuint(g_opens, ==, 1);
    g_assert_cmpuint(g_closes, ==, 1);
    g_assert_cmpuint(g_pushes, ==, 1);
    GstMemory *shared0 = NULL;
    for (guint i = 0; i < 20; i++) {
        GstBuffer *b = gst_harness_pull(h);
        g_assert_cmpuint(GST_BUFFER_PTS(b), ==, i * dur);
        g_assert_cmpuint(GST_BUFFER_DURATION(b), ==, dur);
        if (i >= 1) {
            guint nm = gst_buffer_n_memory(b);
            g_assert_cmpuint(nm, >=, 1);
            for (guint m = 0; m < nm; m++)
                g_assert_true(GST_MINI_OBJECT_FLAG_IS_SET(gst_buffer_peek_memory(b, m), GST_MEMORY_FLAG_READONLY));
            if (i == 1) shared0 = gst_buffer_peek_memory(b, 0);
            else g_assert_true(gst_buffer_peek_memory(b, 0) == shared0);
        }
        gst_buffer_unref(b);
    }
    gst_harness_teardown(h);

    /* B-frame reorder 4K freeze: drains 3 queued frames then switches cleanly to frozen */
    g_opens = g_closes = g_pushes = 0; g_reorder = TRUE;
    h = gst_harness_new_with_element(g_object_new(gst_stratos_get_type(), NULL), "sink", "src");
    gst_harness_set_src_caps_str(h, "video/x-h264,stream-format=byte-stream,alignment=au,width=3840,height=2160,framerate=30/1");
    g_assert_cmpint(gst_harness_push(h, au(cc, sps_pps, sizeof(sps_pps), 0, dur)), ==, GST_FLOW_OK);
    guint64 bpts[] = {0, 2 * dur, dur, 3 * dur, 4 * dur};
    for (guint i = 0; i < 5; i++)
        g_assert_cmpint(gst_harness_push(h, au(cc, idr, sizeof(idr), bpts[i], dur)), ==, GST_FLOW_OK);
    g_assert_true(gst_harness_push_event(h, gst_event_new_eos()));
    g_assert_cmpuint(gst_harness_buffers_received(h), ==, 5);
    g_assert_cmpuint(g_opens, ==, 1);
    g_assert_cmpuint(g_closes, ==, 1);
    g_assert_cmpuint(g_pushes, ==, 3);
    gst_harness_teardown(h);

    /* Flush resets frozen state and re-decodes frame #1 cleanly */
    g_opens = g_closes = g_pushes = 0; g_reorder = FALSE;
    h = gst_harness_new_with_element(g_object_new(gst_stratos_get_type(), NULL), "sink", "src");
    gst_harness_set_src_caps_str(h, "video/x-h264,stream-format=byte-stream,alignment=au,width=3840,height=2160,framerate=30/1");
    g_assert_cmpint(gst_harness_push(h, au(cc, sps_pps, sizeof(sps_pps), 0, dur)), ==, GST_FLOW_OK);
    for (guint i = 0; i < 3; i++)
        g_assert_cmpint(gst_harness_push(h, au(cc, idr, sizeof(idr), i * dur, dur)), ==, GST_FLOW_OK);
    g_assert_true(gst_harness_push_event(h, gst_event_new_flush_start()));
    g_assert_true(gst_harness_push_event(h, gst_event_new_flush_stop(TRUE)));
    GstSegment seg; gst_segment_init(&seg, GST_FORMAT_TIME);
    g_assert_true(gst_harness_push_event(h, gst_event_new_segment(&seg)));
    g_assert_cmpint(gst_harness_push(h, au(cc, sps_pps, sizeof(sps_pps), 0, dur)), ==, GST_FLOW_OK);
    for (guint i = 0; i < 3; i++)
        g_assert_cmpint(gst_harness_push(h, au(cc, idr, sizeof(idr), i * dur, dur)), ==, GST_FLOW_OK);
    g_assert_true(gst_harness_push_event(h, gst_event_new_eos()));
    g_assert_cmpuint(g_opens, ==, 2);
    g_assert_cmpuint(g_closes, ==, 2);
    g_assert_cmpuint(g_pushes, ==, 2);
    g_assert_cmpuint(gst_harness_buffers_received(h), ==, 6);
    gst_harness_teardown(h);

    gst_caps_unref(cc);
    puts("GST_BOOT_FREEZE_TEST=PASS");
    return 0;
}
EOF

clang -O2 -Wall -Wextra -Werror $cflags -I"$work/src/tools/media" -Itools/media \
    "$work/test_freeze_patched.c" $libs -o "$work/test_freeze"
"$work/test_freeze"

echo "=== 3. Verify ASan+UBSan ==="
clang -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer -Wall -Wextra -Werror \
    $cflags -I"$work/src/tools/media" -Itools/media \
    "$work/test_freeze_patched.c" $libs -o "$work/test_freeze_asan"
ASAN_OPTIONS=detect_leaks=0 "$work/test_freeze_asan"

echo "=== 4. Verify Android Bionic .so exists ==="
test -s build/gst-stratos-freeze/profile/libgststratos.so
file build/gst-stratos-freeze/profile/libgststratos.so | grep -F "ARM aarch64"
echo "ALL BOOT VIDEO FREEZE CHECKS PASSED"
