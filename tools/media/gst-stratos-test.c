/* Host ABI and flow tests. The mock is a hardware-output queue, not a decoder. */
#include "gststratos.c"
#include <gst/check/gstharness.h>

struct StratosCodec { gint64 pts[8]; guint n; gboolean eos; };
static gboolean reject;
static guint opens, closes;
#ifndef GST_STRATOS_FACTORY_TEST
static GstCaps *clock_caps;
#else
static gboolean hold_output;
#endif
static guint8 y[3 * 8], uv[2 * 8];

StratosCodec *stratos_codec_create(int w,int h,const uint8_t *csd,size_t n,char *err,size_t size)
{
#ifdef GST_STRATOS_FACTORY_TEST
    g_assert_cmpint(w, >, 0); g_assert_cmpint(h, >, 0);
#else
    g_assert_cmpint(w, ==, 4); g_assert_cmpint(h, ==, 4);
#endif
    g_assert_cmpuint(n, >, 8); g_assert_nonnull(csd);
    if (reject) { g_strlcpy(err, "test failure", size); return NULL; }
    opens++;
    return g_new0(StratosCodec, 1);
}
const char *stratos_codec_error(const StratosCodec *c) { (void)c; return "mock"; }
const char *stratos_codec_name(const StratosCodec *c) { (void)c; return "mock"; }
void stratos_codec_destroy(StratosCodec *c) { closes++; g_free(c); }
int stratos_codec_push(StratosCodec *c,const uint8_t *au,size_t n,int64_t pts,int64_t wait)
{
    (void)wait; g_assert_nonnull(au); g_assert_cmpuint(n, >=, 5);
    g_assert_cmpuint(c->n, <, G_N_ELEMENTS(c->pts));
    c->pts[c->n++] = pts;
    return STRATOS_OK;
}
int stratos_codec_drain(StratosCodec *c, int64_t wait) { (void)wait; c->eos=TRUE; return STRATOS_OK; }
int stratos_codec_pull(StratosCodec *c,StratosFrame *out,int64_t wait)
{
    (void)wait;
#ifndef GST_STRATOS_FACTORY_TEST
    if (!c->eos) return STRATOS_AGAIN;
#else
    if (!c->eos && (!c->n || hold_output)) return STRATOS_AGAIN;
#endif
    if (!c->n) return STRATOS_EOS;
    guint first=0;
    for (guint i=1; i<c->n; ++i) if (c->pts[i] < c->pts[first]) first=i;
    out->pts_us=c->pts[first];
    c->pts[first]=c->pts[--c->n];
    memset(y, 0xee, sizeof(y)); memset(uv, 0xcc, sizeof(uv));
    for (int j=0; j<3; ++j) memset(y+j*8, 10+j, 3);
    for (int j=0; j<2; ++j) memset(uv+j*8, 100+j, 4);
    out->width=3; out->height=3; out->format=STRATOS_NV12;
    out->data[0]=y; out->data[1]=uv; out->stride[0]=8; out->stride[1]=8;
    out->color_range=1; out->color_standard=1; out->color_transfer=3;
    return STRATOS_OK;
}
#ifndef GST_STRATOS_FACTORY_TEST
static GstBuffer *packet(const guint8 *data, gsize n, guint64 pts)
{
    GstBuffer *b=gst_buffer_new_allocate(NULL,n,NULL);
    gst_buffer_fill(b,0,data,n);
    GST_BUFFER_PTS(b)=pts;
    GST_BUFFER_DURATION(b)=40*GST_MSECOND;
    gst_buffer_add_reference_timestamp_meta(b, clock_caps, pts, GST_BUFFER_DURATION(b));
    return b;
}
static GstHarness *harness(void)
{
    GstHarness *h=gst_harness_new_with_element(g_object_new(gst_stratos_get_type(),NULL),"sink","src");
    gst_harness_set_src_caps_str(h,"video/x-h264,stream-format=byte-stream,alignment=au,width=4,height=4,framerate=25/1");
    return h;
}
int main(int argc,char **argv)
{
    static const guint8 headers[]={0,0,1,0x67,0x42,0,0,1,0x68,0x42};
    static const guint8 picture[]={0,0,1,0x65,0xaa};
    guint64 expected[]={101,40000097,80000089};
    gst_init(&argc,&argv);
    clock_caps = gst_caps_new_empty_simple("timestamp/wine");
    GstHarness *h=harness();
    g_assert_cmpint(gst_harness_push(h,packet(headers,sizeof(headers),0)),==,GST_FLOW_OK);
    for (guint i=0;i<3;i++) {
        guint decode_order[]={0,2,1};
        g_assert_cmpint(gst_harness_push(h,packet(picture,sizeof(picture),expected[decode_order[i]])),==,GST_FLOW_OK);
    }
    g_assert_cmpuint(gst_harness_buffers_received(h),==,0);
    g_assert_true(gst_harness_push_event(h,gst_event_new_eos()));
    g_assert_cmpuint(gst_harness_buffers_received(h),==,3);
    GstCaps *caps=gst_pad_get_current_caps(h->sinkpad);
    GstVideoInfo info;
    g_assert_true(gst_video_info_from_caps(&info,caps));
    g_assert_cmpint(info.width,==,3); g_assert_cmpint(info.height,==,3);
    g_assert_cmpint(info.colorimetry.range,==,GST_VIDEO_COLOR_RANGE_0_255);
    g_assert_cmpint(info.colorimetry.matrix,==,GST_VIDEO_COLOR_MATRIX_BT709);
    for (guint i=0;i<3;i++) {
        GstBuffer *b=gst_harness_pull(h);
        GstVideoFrame out;
        g_assert_cmpuint(GST_BUFFER_PTS(b),==,expected[i]);
        GstReferenceTimestampMeta *meta = gst_buffer_get_reference_timestamp_meta(b, clock_caps);
        g_assert_nonnull(meta);
        g_assert_cmpuint(meta->timestamp,==,expected[i]);
        g_assert_true(gst_video_frame_map(&out,&info,b,GST_MAP_READ));
        for (guint p=0;p<2;p++) {
            const guint8 *base=GST_VIDEO_FRAME_PLANE_DATA(&out,p);
            for (int row=0;row<(p?2:3);row++)
                for (int col=0;col<(p?4:3);col++)
                    g_assert_cmpuint(base[row*GST_VIDEO_FRAME_PLANE_STRIDE(&out,p)+col],==,(p?100:10)+row);
        }
        gst_video_frame_unmap(&out);
        gst_buffer_unref(b);
    }
    gst_caps_unref(caps);
    gst_harness_teardown(h);
    h=harness();
    reject=TRUE;
    g_assert_cmpint(gst_harness_push(h,packet(headers,sizeof(headers),0)),==,GST_FLOW_OK);
    g_assert_cmpint(gst_harness_push(h,packet(picture,sizeof(picture),0)),==,GST_FLOW_ERROR);
    g_assert_cmpuint(opens,==,1);
    g_assert_cmpuint(closes,==,opens);
    gst_harness_teardown(h);
    gst_caps_unref(clock_caps);
    return 0;
}
#endif
