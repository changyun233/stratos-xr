/* Internal to gststratos.c. Use its existing stratoscodec debug category. */
#ifndef STRATOS_CONVERSION_TRACE_H
#define STRATOS_CONVERSION_TRACE_H
#include <gst/base/gstbasetransform.h>

/* Only static labels enter the message. Do not serialize caps, object names,
 * URIs, negotiated private fields, timestamps or buffer contents. */
typedef struct { const char *format, *color; int width, height; } RawVideo;

static gboolean read_raw(GstPad *pad, RawVideo *out)
{
    static const char *const formats[] = {
        "NV12", "NV21", "I420", "YV12", "YUY2", "UYVY", "RGB", "BGR",
        "RGBA", "BGRA", "RGBx", "BGRx", "ARGB", "ABGR", "xRGB", "xBGR", "P010_10LE"
    };
    static const char *const colors[] = {
        "bt709", "bt601", "sRGB", "bt2020", "bt2020-10", "bt2100-pq", "bt2100-hlg"
    };
    GstCaps *caps = gst_pad_get_current_caps(pad);
    if (!caps) return FALSE;
    gboolean ok = FALSE;
    if (gst_caps_is_fixed(caps) && gst_caps_get_size(caps) == 1) {
        const GstStructure *st = gst_caps_get_structure(caps, 0);
        const char *format = gst_structure_get_string(st, "format");
        const char *color = gst_structure_get_string(st, "colorimetry");
        ok = gst_structure_has_name(st, "video/x-raw") && format &&
             gst_structure_get_int(st, "width", &out->width) && out->width > 0 && out->width <= 16384 &&
             gst_structure_get_int(st, "height", &out->height) && out->height > 0 && out->height <= 16384;
        out->format = "other";
        out->color = !color ? "absent" : !strcmp(color, "0:0:0:0") ? "unset" : "other";
        for (guint i = 0; i < G_N_ELEMENTS(formats); i++)
            if (!g_strcmp0(format, formats[i])) out->format = formats[i];
        for (guint i = 0; i < G_N_ELEMENTS(colors); i++)
            if (!g_strcmp0(color, colors[i])) out->color = colors[i];
    }
    gst_caps_unref(caps);
    return ok;
}

static GQuark conversion_key(void)
{
    return g_quark_from_static_string("stratos-conversion-armed");
}

static GstPadProbeReturn conversion_output(GstPad *pad, GstPadProbeInfo *info, gpointer stage)
{
    GstElement *e = gst_pad_get_parent_element(pad);
    (void)info;
    if (e && GST_IS_BASE_TRANSFORM(e)) {
        GstPad *sink = gst_element_get_static_pad(e, "sink");
        RawVideo in, out;
        if (sink && read_raw(sink, &in) && read_raw(pad, &out))
            GST_INFO("raw-conversion stage=%s in=%s size_in=%dx%d color_in=%s "
                     "out=%s size_out=%dx%d color_out=%s passthrough=%d",
                     GPOINTER_TO_UINT(stage) == 1 ? "first" : "second",
                     in.format, in.width, in.height, in.color,
                     out.format, out.width, out.height, out.color,
                     !!gst_base_transform_is_passthrough(GST_BASE_TRANSFORM(e)));
        if (sink) gst_object_unref(sink);
    }
    if (e) gst_object_unref(e);
    g_object_set_qdata(G_OBJECT(pad), conversion_key(), NULL);
    return GST_PAD_PROBE_REMOVE;
}

/* Follow the synchronous Wine path, including decodebin proxy pads. Do not
 * inspect sibling branches, cross queues or retain the decoder in a probe. */
static void sample_conversion(GstVideoDecoder *decoder)
{
    GstPad *src = gst_object_ref(GST_VIDEO_DECODER_SRC_PAD(decoder));
    guint stage = 0;
    for (guint step = 0; src && step < 16 && stage < 2; ++step) {
        GstPad *peer = gst_pad_get_peer(src);
        gst_object_unref(src);
        src = NULL;
        if (!peer) break;
        if (GST_IS_PROXY_PAD(peer)) {
            src = (GstPad *)gst_proxy_pad_get_internal(GST_PROXY_PAD(peer));
        } else {
            GstElement *e = gst_pad_get_parent_element(peer);
            GstElementFactory *factory = e ? gst_element_get_factory(e) : NULL;
            const char *kind = factory ? GST_OBJECT_NAME(factory) : NULL;
            if (kind && (!strcmp(kind, "videoconvert") || !strcmp(kind, "capssetter") ||
                         !strcmp(kind, "deinterlace") || !strcmp(kind, "videoflip") ||
                         !strcmp(kind, "capsfilter")))
                src = gst_element_get_static_pad(e, "src");
            if (src && !strcmp(kind, "videoconvert")) {
                stage++;
                /* At most one outstanding probe per converter, even if the
                 * next raw buffer never arrives. The pad owns its lifetime. */
                if (g_object_replace_qdata(G_OBJECT(src), conversion_key(), NULL,
                        GINT_TO_POINTER(1), NULL, NULL) &&
                    !gst_pad_add_probe(src, GST_PAD_PROBE_TYPE_BUFFER, conversion_output,
                            GUINT_TO_POINTER(stage), NULL))
                    g_object_set_qdata(G_OBJECT(src), conversion_key(), NULL);
            }
            if (e) gst_object_unref(e);
        }
        gst_object_unref(peer);
    }
    if (src) gst_object_unref(src);
    if (!stage) GST_INFO("raw-conversion stage=unobserved");
}
#endif
