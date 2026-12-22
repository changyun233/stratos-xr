/* Host-only fixture. Use a fake monotonic clock and an explicit heap-info result. */
#include <gst/video/gstvideodecoder.h>
#include <gst/check/gstharness.h>
#include <malloc.h>

static GstHarness *active;
static gint64 test_us;
static guint heap_calls;
static guint last_heaped_frame;
static const char *test_program;

static struct mallinfo test_mallinfo(void)
{
    guint frames = gst_harness_buffers_received(active);
    g_assert_cmpuint(frames - last_heaped_frame, >=, 600);
    last_heaped_frame = frames;
    heap_calls++;
    test_us += 23;
    return (struct mallinfo) {
        .arena = 101,
        .hblkhd = 102,
        .uordblks = 103,
        .fordblks = 104,
        .keepcost = 105,
    };
}

#define getprogname() test_program
#define mallinfo() test_mallinfo()
#define g_get_monotonic_time() test_us
#define GST_STRATOS_FACTORY_TEST 1
#include "gst-stratos-test.c"
#undef g_get_monotonic_time
#undef mallinfo
#undef getprogname

static GstBuffer *packet(const guint8 *data, gsize size, guint64 frame)
{
    GstBuffer *buffer = gst_buffer_new_allocate(NULL, size, NULL);
    gst_buffer_fill(buffer, 0, data, size);
    GST_BUFFER_PTS(buffer) = frame * 20 * GST_MSECOND;
    GST_BUFFER_DURATION(buffer) = 20 * GST_MSECOND;
    return buffer;
}

int main(int argc, char **argv)
{
    g_assert_cmpint(argc, ==, 3);
    test_program = argv[1];
    guint expected = (guint)g_ascii_strtoull(argv[2], NULL, 10);
    gst_init(&argc, &argv);
    static const guint8 headers[] = {0,0,1,0x67,0x42,0,0,1,0x68,0x42};
    static const guint8 picture[] = {0,0,1,0x65,0xaa};
    active = gst_harness_new_with_element(g_object_new(gst_stratos_get_type(),NULL), "sink", "src");
    gst_harness_set_src_caps_str(active,
        "video/x-h264,stream-format=byte-stream,alignment=au,width=4,height=4,framerate=50/1");
    g_assert_cmpint(gst_harness_push(active, packet(headers, sizeof(headers), 0)), ==, GST_FLOW_OK);
    for (guint i = 1; i <= 1240; ++i) {
        test_us += 20000;
        g_assert_cmpint(gst_harness_push(active, packet(picture, sizeof(picture), i)), ==, GST_FLOW_OK);
        GstBuffer *buffer = gst_harness_pull(active);
        g_assert_cmpuint(GST_BUFFER_PTS(buffer), ==, i * 20 * GST_MSECOND);
        gst_buffer_unref(buffer);
    }
    g_assert_true(gst_harness_push_event(active, gst_event_new_eos()));
    g_assert_cmpuint(gst_harness_buffers_received(active), ==, 1240);
    g_assert_cmpuint(heap_calls, ==, expected);
    gst_harness_teardown(active);
    g_assert_cmpuint(opens, ==, closes);
    gst_deinit();
    return 0;
}
