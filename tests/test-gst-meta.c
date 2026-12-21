/* Diagnostics only. Independent raw-video bins under the real GStreamer host runtime. */
#define STRATOS_CONVERSION_META
#define GST_STRATOS_FACTORY_TEST
#include "../tools/media/gst-stratos-test.c"

static GObject *start_owner(void)
{
    GObject *owner = g_object_new(G_TYPE_OBJECT, NULL);
    meta_start(owner);
    meta_start(owner);
    g_assert_nonnull(g_object_get_qdata(owner, g_quark_from_string("stratos-meta-scope")));
    return owner;
}

static GstHarness *new_bin(void)
{
    return gst_harness_new_parse("videoconvert n-threads=8 name=PRIVATE_NAME ! "
                                 "capsfilter caps=video/x-raw,format=BGRA");
}

static void set_site(GstHarness *h, gboolean jpeg)
{
    GstCaps *caps = gst_caps_new_simple("video/x-raw", "format", G_TYPE_STRING, "NV12",
        "width", G_TYPE_INT, 32, "height", G_TYPE_INT, 24, "framerate", GST_TYPE_FRACTION, 30, 1,
        "chroma-site", G_TYPE_STRING, jpeg ? "jpeg" : "mpeg2", "colorimetry", G_TYPE_STRING,
        "bt709", "unrelated", G_TYPE_STRING, "PRIVATE_FIELD", NULL);
    gst_harness_set_src_caps(h, caps);
}

static void publish_raw(GstHarness *h)
{
    GstBuffer *src = gst_buffer_new_allocate(NULL, 32 * 24 * 3 / 2, NULL);
    gst_buffer_memset(src, 0, 128, 32 * 24 * 3 / 2);
    GstBuffer *out = gst_harness_push_and_pull(h, src);
    g_assert_nonnull(out);
    g_assert_cmpuint(gst_buffer_get_size(out), ==, 32 * 24 * 4);
    gst_buffer_unref(out);
}

static void check_pad(GstPad *p, gboolean events, gboolean buffer)
{
    g_assert_cmpint(!!g_object_get_qdata(G_OBJECT(p), g_quark_from_string("stratos-meta-events")), ==, events);
    g_assert_cmpint(!!g_object_get_qdata(G_OBJECT(p), g_quark_from_string("stratos-meta-buffer")), ==, buffer);
}

static void lifecycle(void)
{
    GObject *owner = start_owner();
    GstHarness *h = new_bin();
    GstElement *e = gst_harness_find_element(h, "videoconvert");
    g_assert_nonnull(e);
    GstPad *sink = gst_element_get_static_pad(e, "sink"), *src = gst_element_get_static_pad(e, "src");
    check_pad(sink, TRUE, FALSE);
    set_site(h, FALSE);
    check_pad(src, TRUE, TRUE);
    publish_raw(h);
    check_pad(src, TRUE, FALSE);
    for (int i = 0; i < 10; ++i) publish_raw(h);
    set_site(h, TRUE);
    set_site(h, FALSE);
    set_site(h, TRUE);
    check_pad(src, TRUE, TRUE);
    publish_raw(h);
    GstStructure *cfg = gst_structure_new("PRIVATE_CONFIG", GST_VIDEO_CONVERTER_OPT_THREADS,
                                           G_TYPE_UINT, 3, "secret", G_TYPE_STRING, "PRIVATE", NULL);
    g_object_set(e, "converter-config", cfg, NULL);
    gst_structure_free(cfg);
    set_site(h, FALSE);
    publish_raw(h);
    set_site(h, TRUE);
    check_pad(src, TRUE, TRUE);
    /* Keep the bin alive over plugin object finalization. */
    g_object_unref(owner);
    check_pad(src, FALSE, FALSE);
    check_pad(sink, FALSE, FALSE);
    publish_raw(h);
    set_site(h, FALSE);
    publish_raw(h);
    gst_object_unref(src);
    gst_object_unref(sink);
    gst_object_unref(e);
    gst_harness_teardown(h);
    /* Exercise repeated add/remove while pads stay alive. */
    owner = start_owner();
    GstElement *bin = gst_bin_new(NULL);
    e = gst_element_factory_make("videoconvert", NULL);
    gst_object_ref_sink(e);
    for (int i = 0; i < 10; ++i) {
        g_assert_true(gst_bin_add(GST_BIN(bin), e));
        g_assert_true(gst_bin_remove(GST_BIN(bin), e));
    }
    MetaScope *scope = g_object_get_qdata(owner, g_quark_from_string("stratos-meta-scope"));
    g_assert_cmpuint(g_list_length(scope->probes), ==, 2);
    gst_object_unref(e);
    gst_object_unref(bin);
    g_assert_null(scope->probes);
    g_object_unref(owner);
}

static gpointer concurrent(gpointer data)
{
    GAsyncQueue *queue = data;
    for (int i = 0; i < 40; i++) {
        GstHarness *h = new_bin();
        set_site(h, FALSE);
        publish_raw(h);
        if (!i) g_async_queue_push(queue, GINT_TO_POINTER(1));
        set_site(h, TRUE);
        if (i & 1) publish_raw(h);
        gst_harness_teardown(h);
    }
    return NULL;
}

static void stress(void)
{
    for (int i = 0; i < 5; i++) {
        GAsyncQueue *queue = g_async_queue_new();
        GObject *owner = start_owner();
        GThread *threads[4];
        for (guint j = 0; j < G_N_ELEMENTS(threads); j++)
            threads[j] = g_thread_new("raw-test", concurrent, queue);
        for (guint j = 0; j < G_N_ELEMENTS(threads); j++) g_async_queue_pop(queue);
        g_object_unref(owner);
        for (guint j = 0; j < G_N_ELEMENTS(threads); j++) g_thread_join(threads[j]);
        g_async_queue_unref(queue);
    }
}

int main(int argc, char **argv)
{
    gst_init(&argc, &argv);
    GST_DEBUG_CATEGORY_INIT(stratos_category, "stratoscodec", 0, "Android hardware AVC");
    if (argc == 2 && !strcmp(argv[1], "--stress")) stress();
    else lifecycle();
    gst_deinit();
}
