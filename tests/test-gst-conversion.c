/* Host-only hardware queue mock. No media file, video decoder or device required. */
#define GST_STRATOS_FACTORY_TEST
#include "../tools/media/gst-stratos-test.c"

#ifdef STRATOS_REVIEW_CONVERSION
static void check_raw(GstPad *pad, const char *format, const char *color, int w, int h,
                      const char *want_format, const char *want_color)
{
    GstCaps *caps = gst_caps_new_simple("video/x-raw", "format", G_TYPE_STRING, format,
        "width", G_TYPE_INT, w, "height", G_TYPE_INT, h, "private", G_TYPE_STRING, "PRIVATE", NULL);
    if (color) gst_caps_set_simple(caps, "colorimetry", G_TYPE_STRING, color, NULL);
    GstEvent *ev = gst_event_new_caps(caps);
    g_assert_cmpint(gst_pad_store_sticky_event(pad, ev), ==, GST_FLOW_OK);
    gst_event_unref(ev);
    RawVideo v;
    if (want_format) {
        g_assert_true(read_raw(pad, &v));
        g_assert_cmpstr(v.format, ==, want_format);
        g_assert_cmpstr(v.color, ==, want_color);
        g_assert_cmpint(v.width, ==, w);
        g_assert_cmpint(v.height, ==, h);
    } else g_assert_false(read_raw(pad, &v));
    gst_caps_unref(caps);
}
#endif

static GstBuffer *unit(guint n)
{
    /* Minimal headers and one mock picture token, never decoded. */
    static const guint8 data[] = {0,0,1,0x67,0x42, 0,0,1,0x68,0x42, 0,0,1,0x65,0xaa};
    GstBuffer *b = gst_buffer_new_allocate(NULL, sizeof(data), NULL);
    gst_buffer_fill(b, 0, data, sizeof(data));
    GST_BUFFER_PTS(b) = n * GST_SECOND / 30;
    GST_BUFFER_DURATION(b) = GST_SECOND / 30;
    return b;
}

static void restart(GstHarness *h)
{
    GstSegment seg;
    gst_segment_init(&seg, GST_FORMAT_TIME);
    g_assert_true(gst_harness_push_event(h, gst_event_new_flush_start()));
    g_assert_true(gst_harness_push_event(h, gst_event_new_flush_stop(TRUE)));
    g_assert_true(gst_harness_push_event(h, gst_event_new_segment(&seg)));
}

static void replay(void)
{
    GstStratos *s = g_object_new(gst_stratos_get_type(), NULL);
    GstHarness *h = gst_harness_new_with_element(GST_ELEMENT(s), "sink", "src");
    gst_harness_set_src_caps_str(h,
        "video/x-h264,stream-format=byte-stream,alignment=au,width=4,height=4,framerate=30/1");
    for (guint loop = 0; loop < 2; ++loop) {
        if (loop) restart(h);
        for (guint i = 0; i < 7005; ++i) {
            g_assert_cmpint(gst_harness_push(h, unit(i)), ==, GST_FLOW_OK);
            GstBuffer *b = gst_harness_try_pull(h);
            g_assert_nonnull(b);
            gst_buffer_unref(b);
            g_assert_true(g_queue_is_empty(&s->pending));
            g_assert_null(gst_video_decoder_get_frames(GST_VIDEO_DECODER(s)));
            g_assert_null(s->prefix);
        }
        g_assert_nonnull(s->codec);
        g_assert_true(gst_harness_push_event(h, gst_event_new_eos()));
        g_assert_null(s->codec);
        g_assert_cmpuint(closes, ==, opens);
        g_assert_cmpuint(s->finished, ==, 0);
    }
    restart(h);
    hold_output = TRUE;
    for (guint i = 0; i < 4; i++) {
        g_assert_cmpint(gst_harness_push(h, unit(i)), ==, GST_FLOW_OK);
        g_assert_cmpuint(s->pending.length, ==, i + 1);
    }
    restart(h);
    g_assert_null(s->codec);
    g_assert_true(g_queue_is_empty(&s->pending));
    g_assert_null(gst_video_decoder_get_frames(GST_VIDEO_DECODER(s)));
    g_assert_cmpuint(closes, ==, opens);
    g_assert_cmpint(gst_harness_push(h, unit(0)), ==, GST_FLOW_OK);
    g_assert_cmpuint(s->pending.length, ==, 1);
    g_assert_cmpuint(opens, ==, 4);
    gst_harness_teardown(h);
    g_assert_cmpuint(closes, ==, opens);
    g_assert_null(s->codec);
    g_assert_true(g_queue_is_empty(&s->pending));
    g_assert_null(s->csd);
    g_assert_null(s->input);
    g_assert_null(s->output);
    gst_object_unref(s);
}

int main(int argc, char **argv)
{
    gst_init(&argc, &argv);
    g_assert_cmpint(argc, ==, 2);
    if (!strcmp(argv[1], "replay")) {
#ifdef STRATOS_REVIEW_CONVERSION
        GstPad *pad = gst_pad_new(NULL, GST_PAD_SRC);
        g_assert_true(gst_pad_set_active(pad, TRUE));
        check_raw(pad, "PRIVATE_FORMAT", "PRIVATE_COLOR", 3840, 2160, "other", "other");
        check_raw(pad, "NV12", NULL, 3840, 2160, "NV12", "absent");
        check_raw(pad, "I420", "bt709", 3840, 2160, "I420", "bt709");
        check_raw(pad, "NV12", "0:0:0:0", 3840, 2160, "NV12", "unset");
        check_raw(pad, "NV12", "bt709", 0, 2160, NULL, NULL);
        check_raw(pad, "NV12", "bt709", 3840, 16385, NULL, NULL);
        gst_pad_set_active(pad, FALSE);
        gst_object_unref(pad);
#endif
        replay();
    } else {
        g_assert_true(plugin_init(NULL));
        const char *chain = !strcmp(argv[1], "queue") ? "queue ! videoconvert" :
            "capssetter caps=video/x-raw,colorimetry=(string)0:0:0:0 ! videoconvert ! "
            "deinterlace ! videoflip ! videoconvert";
        char *spec = g_strdup_printf("stratosh264dec ! %s ! capsfilter caps=video/x-raw,format=%s",
            chain, !strcmp(argv[1], "queue") ? "I420" : argv[1]);
        GstHarness *h = gst_harness_new_parse(spec);
        g_free(spec);
        gst_harness_set_src_caps_str(h,
            "video/x-h264,stream-format=byte-stream,alignment=au,width=4,height=4,framerate=30/1");
        for (guint i = 0; i < 72; i++) {
            g_assert_cmpint(gst_harness_push(h, unit(i)), ==, GST_FLOW_OK);
            GstBuffer *b = gst_harness_pull(h);
            g_assert_nonnull(b);
            gst_buffer_unref(b);
        }
        g_assert_true(gst_harness_push_event(h, gst_event_new_eos()));
        gst_harness_teardown(h);
    }
    gst_deinit();
    return 0;
}
