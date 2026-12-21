/* Hardware H.264 decoder for Wine's synchronous GStreamer transform. */
#include <gst/video/gstvideodecoder.h>
#include <string.h>
#include "stratos_codec.h"

GST_DEBUG_CATEGORY_STATIC(stratos_category);
#define GST_CAT_DEFAULT stratos_category
#ifdef STRATOS_REVIEW_CONVERSION
#include "gst-conversion-trace.h"
#endif
#define PACKAGE "stratos-xr"
#define MAX_HEADERS (1024u * 1024u)
#define WAIT_US 10000
#define STALL_US (5 * G_USEC_PER_SEC)

typedef struct {
    gint64 token;
    GstVideoCodecFrame *frame;
} Pending;

typedef struct {
    GstVideoDecoder parent;
    GstVideoCodecState *input, *output;
    StratosCodec *codec;
    GBytes *csd;
    GstBuffer *prefix;
    GQueue pending;
    gint64 last_token, report_time;
    guint64 finished, reported;
} GstStratos;
typedef GstVideoDecoderClass GstStratosClass;
G_DEFINE_TYPE(GstStratos, gst_stratos, GST_TYPE_VIDEO_DECODER)

static GstStaticPadTemplate sink_template = GST_STATIC_PAD_TEMPLATE("sink", GST_PAD_SINK,
    GST_PAD_ALWAYS, GST_STATIC_CAPS("video/x-h264, stream-format=(string)byte-stream, alignment=(string)au"));
static GstStaticPadTemplate src_template = GST_STATIC_PAD_TEMPLATE("src", GST_PAD_SRC,
    GST_PAD_ALWAYS, GST_STATIC_CAPS("video/x-raw, format=(string){ I420, NV12 }"));

static GstFlowReturn failure(GstStratos *s, const char *message)
{
    GST_ELEMENT_ERROR(s, STREAM, DECODE, ("%s", message), ("%s",
        s->codec ? stratos_codec_error(s->codec) : "hardware H.264 decoder"));
    return GST_FLOW_ERROR;
}

static void discard_pending(GstStratos *s)
{
    Pending *p;
    while ((p = g_queue_pop_head(&s->pending))) {
        gst_video_decoder_release_frame(GST_VIDEO_DECODER(s), p->frame);
        g_free(p);
    }
    gst_clear_buffer(&s->prefix);
}

static gboolean flush(GstVideoDecoder *dec)
{
    GstStratos *s = (GstStratos *)dec;
    discard_pending(s);
    if (s->codec) stratos_codec_destroy(s->codec);
    s->codec = NULL;
    s->last_token = 0;
    s->finished = s->reported = 0;
    return TRUE;
}

static gboolean stop(GstVideoDecoder *dec)
{
    GstStratos *s = (GstStratos *)dec;
    flush(dec);
    g_clear_pointer(&s->input, gst_video_codec_state_unref);
    g_clear_pointer(&s->output, gst_video_codec_state_unref);
    g_clear_pointer(&s->csd, g_bytes_unref);
    return TRUE;
}

/* Locate Annex B NAL-unit boundaries. The hardware consumes the original bytes. */
static gsize start_code(const guint8 *p, gsize size, gsize i)
{
    for (; size - i >= 3; ++i)
        if (!p[i] && !p[i+1] && p[i+2] == 1) break;
    return size - i < 3 ? size : i;
}

static gboolean inspect_au(GstStratos *s, const guint8 *data, gsize size, gboolean *picture)
{
    static const guint8 prefix[] = {0, 0, 0, 1};
    GByteArray *config = NULL;
    gboolean sps = FALSE, pps = FALSE, valid = FALSE;
    gsize i = start_code(data, size, 0);
    *picture = FALSE;
    if (i == size) return FALSE;
    for (gsize j = 0; j < i; j++) if (data[j]) return FALSE;
    while (i < size) {
        gsize pos = i + 3, next = start_code(data, size, pos), end = next;
        while (end > pos && !data[end-1]) --end;
        if (pos == end || (data[pos] & 0x80)) goto done;
        guint type = data[pos] & 31;
        if (type >= 1 && type <= 5) *picture = TRUE;
        if (type == 7 || type == 8) {
            if (!config) config = g_byte_array_new();
            if (end - pos > MAX_HEADERS - 4 || config->len > MAX_HEADERS - 4 - (end-pos)) goto done;
            g_byte_array_append(config, prefix, sizeof(prefix));
            g_byte_array_append(config, data+pos, (guint)(end-pos));
            if (type == 7) sps = TRUE; else pps = TRUE;
        }
        i = next;
    }
    if (sps && pps) {
        g_clear_pointer(&s->csd, g_bytes_unref);
        s->csd = g_byte_array_free_to_bytes(config);
        config = NULL;
    }
    valid = TRUE;
done:
    if (config) g_byte_array_unref(config);
    return valid;
}

static gboolean open_hardware(GstStratos *s)
{
    char error[256] = {0};
    gsize size = 0;
    const guint8 *csd = s->csd ? g_bytes_get_data(s->csd, &size) : NULL;
    if (s->codec) return TRUE;
    s->codec = stratos_codec_create(s->input->info.width, s->input->info.height,
                                   csd, size, error, sizeof(error));
    if (!s->codec) {
        GST_ELEMENT_ERROR(s, RESOURCE, OPEN_READ, ("Qualcomm H.264 decoder unavailable"), ("%s", error));
        return FALSE;
    }
    s->report_time = g_get_monotonic_time();
    GST_INFO_OBJECT(s, "hardware-open component=%s input=%dx%d",
                    stratos_codec_name(s->codec), s->input->info.width, s->input->info.height);
    return TRUE;
}

static void apply_color(GstVideoColorimetry *c, const StratosFrame *f)
{
    if (f->color_range == 1) c->range = GST_VIDEO_COLOR_RANGE_0_255;
    if (f->color_range == 2) c->range = GST_VIDEO_COLOR_RANGE_16_235;
    switch (f->color_standard) {
    case 1: c->matrix = GST_VIDEO_COLOR_MATRIX_BT709; c->primaries = GST_VIDEO_COLOR_PRIMARIES_BT709; break;
    case 2: c->matrix = GST_VIDEO_COLOR_MATRIX_BT601; c->primaries = GST_VIDEO_COLOR_PRIMARIES_BT470BG; break;
    case 4: c->matrix = GST_VIDEO_COLOR_MATRIX_BT601; c->primaries = GST_VIDEO_COLOR_PRIMARIES_SMPTE170M; break;
    case 6: c->matrix = GST_VIDEO_COLOR_MATRIX_BT2020; c->primaries = GST_VIDEO_COLOR_PRIMARIES_BT2020; break;
    }
    switch (f->color_transfer) {
    case 1: c->transfer = GST_VIDEO_TRANSFER_GAMMA10; break;
    case 3: /* Android's SDR label includes several curves. Keep a specific input transfer. */
        if (c->transfer == GST_VIDEO_TRANSFER_UNKNOWN) c->transfer = GST_VIDEO_TRANSFER_BT709;
        break;
    case 6: c->transfer = GST_VIDEO_TRANSFER_SMPTE2084; break;
    case 7: c->transfer = GST_VIDEO_TRANSFER_ARIB_STD_B67; break;
    }
}

static gboolean configure_output(GstStratos *s, const StratosFrame *f)
{
    GstVideoColorimetry color = s->input->info.colorimetry;
    GstVideoFormat format;
    if (f->format == STRATOS_I420) format = GST_VIDEO_FORMAT_I420;
    else if (f->format == STRATOS_NV12) format = GST_VIDEO_FORMAT_NV12;
    else return FALSE;
    if (f->width <= 0 || f->height <= 0 || f->width > 16384 || f->height > 16384) return FALSE;
    apply_color(&color, f);
    if (s->output && GST_VIDEO_INFO_FORMAT(&s->output->info) == format &&
        s->output->info.width == f->width && s->output->info.height == f->height &&
        gst_video_colorimetry_is_equal(&color, &s->output->info.colorimetry)) return TRUE;
    g_clear_pointer(&s->output, gst_video_codec_state_unref);
    s->output = gst_video_decoder_set_output_state(GST_VIDEO_DECODER(s), format, f->width, f->height, s->input);
    if (!s->output) return FALSE;
    s->output->info.colorimetry = color;
    return gst_video_decoder_negotiate(GST_VIDEO_DECODER(s));
}

static Pending *find_pending(GstStratos *s, gint64 token)
{
    for (GList *i = s->pending.head; i; i = i->next) {
        Pending *p = i->data;
        if (p->token == token) return p;
    }
    return NULL;
}

static GstFlowReturn publish(GstStratos *s, const StratosFrame *out)
{
    GstVideoDecoder *dec = GST_VIDEO_DECODER(s);
    Pending *p = find_pending(s, out->pts_us);
    GstVideoFrame image;
    GstVideoCodecFrame *frame;
    if (!p) return failure(s, "Hardware returned an unmatched presentation timestamp");
    if (!configure_output(s, out)) return failure(s, "Cannot negotiate hardware output format");
    frame = p->frame;
    GstFlowReturn flow = gst_video_decoder_allocate_output_frame(dec, frame);
    if (flow != GST_FLOW_OK) return flow;
    if (!gst_video_frame_map(&image, &s->output->info, frame->output_buffer, GST_MAP_WRITE))
        return failure(s, "Cannot map negotiated video planes");
    for (guint i = 0; i < GST_VIDEO_FRAME_N_PLANES(&image); ++i) {
        gint rows = i ? (out->height+1)/2 : out->height;
        gint bytes = i ? ((out->width+1)/2) * (out->format == STRATOS_NV12 ? 2 : 1) : out->width;
        gint stride = GST_VIDEO_FRAME_PLANE_STRIDE(&image, i);
        guint8 *dst = GST_VIDEO_FRAME_PLANE_DATA(&image, i);
        if (!out->data[i] || out->stride[i] < bytes || stride < bytes) {
            gst_video_frame_unmap(&image);
            return failure(s, "Invalid decoded plane stride");
        }
        for (gint row = 0; row < rows; row++)
            memcpy(dst + (gsize)row * stride, out->data[i] + (gsize)row * out->stride[i], bytes);
    }
    gst_video_frame_unmap(&image);
    g_queue_remove(&s->pending, p);
    g_free(p);
    flow = gst_video_decoder_finish_frame(dec, frame);
    if (flow == GST_FLOW_OK) {
        s->finished++;
        if (gst_debug_category_get_threshold(stratos_category) >= GST_LEVEL_INFO) {
            gint64 now = g_get_monotonic_time();
            if (s->finished == 1 || now - s->report_time >= G_USEC_PER_SEC) {
                GST_INFO_OBJECT(s, "hardware-output component=%s size=%dx%d format=%s "
                    "standard=%d range=%d transfer=%d frames=%" G_GUINT64_FORMAT
                    " elapsed_us=%" G_GINT64_FORMAT " total=%" G_GUINT64_FORMAT,
                    stratos_codec_name(s->codec), out->width, out->height,
                    out->format == STRATOS_I420 ? "I420" : "NV12", out->color_standard,
                    out->color_range, out->color_transfer, s->finished - s->reported,
                    now - s->report_time, s->finished);
#ifdef STRATOS_REVIEW_CONVERSION
                sample_conversion(dec);
#endif
                s->report_time = now;
                s->reported = s->finished;
            }
        }
    }
    return flow;
}

static GstFlowReturn pull(GstStratos *s, gint64 wait_us, int *status)
{
    StratosFrame output = {0};
    *status = stratos_codec_pull(s->codec, &output, wait_us);
    if (*status == STRATOS_OK) return publish(s, &output);
    if (*status == STRATOS_AGAIN || *status == STRATOS_EOS) return GST_FLOW_OK;
    return failure(s, "Hardware output failed");
}

static GstFlowReturn drain(GstVideoDecoder *dec)
{
    GstStratos *s = (GstStratos *)dec;
    gint64 deadline = g_get_monotonic_time() + STALL_US;
    gboolean sent = FALSE;
    if (!s->codec) return GST_FLOW_OK;
    for (;;) {
        int status;
        if (!sent) {
            status = stratos_codec_drain(s->codec, WAIT_US);
            if (status == STRATOS_OK) sent = TRUE;
            else if (status != STRATOS_AGAIN) return failure(s, "Cannot queue hardware EOS");
        }
        GstFlowReturn flow = pull(s, WAIT_US, &status);
        if (flow != GST_FLOW_OK) return flow;
        if (status == STRATOS_EOS) break;
        if (status == STRATOS_OK) deadline = g_get_monotonic_time() + STALL_US;
        if (g_get_monotonic_time() >= deadline) return failure(s, "Hardware EOS timed out");
    }
    if (!g_queue_is_empty(&s->pending)) return failure(s, "Hardware EOS preceded pending pictures");
    GST_INFO_OBJECT(s, "hardware-eos component=%s total=%" G_GUINT64_FORMAT,
                    stratos_codec_name(s->codec), s->finished);
    flush(dec);
    return GST_FLOW_OK;
}

static gboolean set_format(GstVideoDecoder *dec, GstVideoCodecState *state)
{
    GstStratos *s = (GstStratos *)dec;
    if (drain(dec) != GST_FLOW_OK) return FALSE;
    stop(dec);
    s->input = gst_video_codec_state_ref(state);
    /* h264parse usually injects SPS/PPS in-band on byte-stream negotiation. */
    const GValue *header = gst_structure_get_value(gst_caps_get_structure(state->caps, 0), "streamheader");
    if (header && GST_VALUE_HOLDS_BUFFER(header)) {
        GstMapInfo map;
        GstBuffer *b = gst_value_get_buffer(header);
        gboolean picture;
        if (!gst_buffer_map(b, &map, GST_MAP_READ)) return FALSE;
        gboolean ok = inspect_au(s, map.data, map.size, &picture);
        gst_buffer_unmap(b, &map);
        if (!ok) return FALSE;
    }
    return TRUE;
}

static GstFlowReturn handle_frame(GstVideoDecoder *dec, GstVideoCodecFrame *frame)
{
    GstStratos *s = (GstStratos *)dec;
    GstBuffer *input = gst_buffer_ref(frame->input_buffer);
    GstMapInfo map;
    GstFlowReturn flow = GST_FLOW_ERROR;
    gboolean picture;
    gint64 token, deadline;
    int status;
    if (s->prefix) {
        input = gst_buffer_append(s->prefix, input);
        s->prefix = NULL;
    }
    if (!gst_buffer_map(input, &map, GST_MAP_READ)) goto done;
    if (!inspect_au(s, map.data, map.size, &picture)) {
        flow = failure(s, "Expected an Annex B access unit");
        goto unmap;
    }
    if (!picture) {
        if (map.size > MAX_HEADERS) {
            flow = failure(s, "Too much non-picture data");
            goto unmap;
        }
        s->prefix = gst_buffer_ref(input);
        flow = GST_FLOW_OK;
        goto unmap;
    }
    if (!s->input || !open_hardware(s)) goto unmap;
    token = GST_CLOCK_TIME_IS_VALID(frame->pts) ? (gint64)(frame->pts / GST_USECOND) : s->last_token+1;
    while (find_pending(s, token)) token++;
    deadline = g_get_monotonic_time() + STALL_US;
    while ((status = stratos_codec_push(s->codec, map.data, map.size, token, WAIT_US)) == STRATOS_AGAIN) {
        flow = pull(s, WAIT_US, &status);
        if (flow != GST_FLOW_OK) goto unmap;
        if (status == STRATOS_EOS || g_get_monotonic_time() >= deadline) {
            flow = failure(s, "Hardware input stalled");
            goto unmap;
        }
    }
    if (status != STRATOS_OK) {
        flow = failure(s, "Hardware rejected input");
        goto unmap;
    }
    s->last_token = token;
    Pending *p = g_new(Pending, 1);
    p->token = token;
    p->frame = frame;
    g_queue_push_tail(&s->pending, p);
    frame = NULL;
    do {
        flow = pull(s, 0, &status);
    } while (flow == GST_FLOW_OK && status == STRATOS_OK);
    if (flow == GST_FLOW_OK && status == STRATOS_EOS) flow = failure(s, "Unexpected hardware EOS");
unmap:
    gst_buffer_unmap(input, &map);
done:
    gst_buffer_unref(input);
    if (frame) gst_video_decoder_release_frame(dec, frame);
    return flow;
}

static void gst_stratos_init(GstStratos *s)
{
    gst_video_decoder_set_packetized(GST_VIDEO_DECODER(s), TRUE);
}

static void gst_stratos_class_init(GstStratosClass *klass)
{
    GstElementClass *element = GST_ELEMENT_CLASS(klass);
    GST_DEBUG_CATEGORY_INIT(stratos_category, "stratoscodec", 0, "Android hardware AVC");
    gst_element_class_set_static_metadata(element, "Stratos hardware H.264 decoder",
            "Codec/Decoder/Video/Hardware", "Decode AVC with Android MediaCodec", "StratosXR");
    gst_element_class_add_static_pad_template(element, &sink_template);
    gst_element_class_add_static_pad_template(element, &src_template);
    klass->handle_frame = handle_frame;
    klass->set_format = set_format;
    klass->stop = stop;
    klass->flush = flush;
    klass->drain = drain;
    klass->finish = drain;
}

#ifdef STRATOS_CONVERSION_META
#include "gst-conversion-meta.h"
#endif

static gboolean plugin_init(GstPlugin *plugin)
{
#ifdef STRATOS_CONVERSION_META
    /* With a cached registry the decoder class may not be initialized yet. */
    GST_DEBUG_CATEGORY_INIT(stratos_category, "stratoscodec", 0, "Android hardware AVC");
    if (!gst_element_register(plugin, "stratosh264dec", GST_RANK_PRIMARY+1, gst_stratos_get_type()))
        return FALSE;
    if (plugin && gst_debug_category_get_threshold(stratos_category) >= GST_LEVEL_INFO)
        meta_start(G_OBJECT(plugin));
    return TRUE;
#else
    return gst_element_register(plugin, "stratosh264dec", GST_RANK_PRIMARY+1, gst_stratos_get_type());
#endif
}
GST_PLUGIN_DEFINE(GST_VERSION_MAJOR, GST_VERSION_MINOR, stratos, "Android hardware AVC decoder",
                  plugin_init, "0.1", "LGPL", PACKAGE, "https://github.com/changyun233/stratos-xr")
