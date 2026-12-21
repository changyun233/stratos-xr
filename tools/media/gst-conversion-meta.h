/* Optional diagnostics internal to gststratos.c. Observe new converters in all
 * bins in this process, including bins unrelated to the hardware decoder. */
#ifndef STRATOS_GST_CONVERSION_META_H
#define STRATOS_GST_CONVERSION_META_H
#include <gst/video/gstvideofilter.h>
#include <gst/video/video-converter.h>

/* GstPlugin owns the hook. The hook and pad callbacks keep the bookkeeping
 * alive, never the plugin, bin, converter, pad, caps or buffer. Take a strong
 * owner ref during a callback so finalization cannot race new subscriptions. */
typedef struct {
    GWeakRef owner;
    guint signal;
    gulong hook;
    GMutex lock;
    GList *probes;
} MetaScope;

typedef struct {
    MetaScope *scope;
    GWeakRef pad;
    GQuark key;
    gulong id;
} MetaProbe;

static void meta_scope_clear(gpointer data)
{
    MetaScope *scope = data;
    g_weak_ref_clear(&scope->owner);
    g_mutex_clear(&scope->lock);
}

static void meta_unref(gpointer data)
{
    g_atomic_rc_box_release_full(data, meta_scope_clear);
}

static void meta_disconnect(gpointer data)
{
    MetaProbe *probe = data;
    MetaScope *scope = probe->scope;
    g_mutex_lock(&scope->lock);
    scope->probes = g_list_remove(scope->probes, probe);
    g_mutex_unlock(&scope->lock);
    GstPad *pad = g_weak_ref_get(&probe->pad);
    if (pad) {
        g_object_replace_qdata(G_OBJECT(pad), probe->key, probe, NULL, NULL, NULL);
        gst_object_unref(pad);
    }
    g_weak_ref_clear(&probe->pad);
    meta_unref(scope);
    g_atomic_rc_box_release(probe);
}

static void meta_attach(MetaScope *scope, GstPad *pad, GstPadProbeType type, GstPadProbeCallback callback)
{
    GQuark key = g_quark_from_string(type == GST_PAD_PROBE_TYPE_BUFFER ?
            "stratos-meta-buffer" : "stratos-meta-events");
    MetaProbe *probe = g_atomic_rc_box_new0(MetaProbe);
    /* A converter can change bins or negotiate repeatedly before output. */
    if (!g_object_replace_qdata(G_OBJECT(pad), key, NULL, probe, NULL, NULL)) {
        g_atomic_rc_box_release(probe);
        return;
    }
    probe->scope = g_atomic_rc_box_acquire(scope);
    probe->key = key;
    g_weak_ref_init(&probe->pad, pad);
    g_mutex_lock(&scope->lock);
    scope->probes = g_list_prepend(scope->probes, probe);
    g_mutex_unlock(&scope->lock);
    /* A streaming thread can dispatch a non-idle probe before add returns. */
    probe->id = gst_pad_add_probe(pad, type, callback, g_atomic_rc_box_acquire(probe), meta_disconnect);
    if (!probe->id) meta_disconnect(probe);
    g_atomic_rc_box_release(probe);
}

static const char *meta_format(GstVideoFormat fmt)
{
    switch (fmt) {
        case GST_VIDEO_FORMAT_NV12: return "NV12";
        case GST_VIDEO_FORMAT_NV21: return "NV21";
        case GST_VIDEO_FORMAT_I420: return "I420";
        case GST_VIDEO_FORMAT_YV12: return "YV12";
        case GST_VIDEO_FORMAT_YUY2: return "YUY2";
        case GST_VIDEO_FORMAT_UYVY: return "UYVY";
        case GST_VIDEO_FORMAT_BGRA: return "BGRA";
        case GST_VIDEO_FORMAT_BGRx: return "BGRx";
        case GST_VIDEO_FORMAT_RGBA: return "RGBA";
        case GST_VIDEO_FORMAT_RGBx: return "RGBx";
        case GST_VIDEO_FORMAT_ARGB: return "ARGB";
        case GST_VIDEO_FORMAT_ABGR: return "ABGR";
        case GST_VIDEO_FORMAT_RGB: return "RGB";
        case GST_VIDEO_FORMAT_BGR: return "BGR";
        default: return "other";
    }
}

static gboolean meta_valid(const GstVideoInfo *info)
{
    return info->finfo && info->width > 0 && info->width <= 16384 &&
           info->height > 0 && info->height <= 16384;
}

static guint meta_enum(guint value, guint max)
{
    return value <= max ? value : 255;
}

#define META_INFO(i) meta_format(GST_VIDEO_INFO_FORMAT(i)), (i)->width, (i)->height, \
    meta_enum((i)->chroma_site, 15), \
    meta_enum((i)->colorimetry.range, GST_VIDEO_COLOR_RANGE_16_235), \
    meta_enum((i)->colorimetry.matrix, GST_VIDEO_COLOR_MATRIX_BT2020), \
    meta_enum((i)->colorimetry.transfer, GST_VIDEO_TRANSFER_BT601), \
    meta_enum((i)->colorimetry.primaries, GST_VIDEO_COLOR_PRIMARIES_EBU3213)

static GstPadProbeReturn meta_output(GstPad *pad, GstPadProbeInfo *info, gpointer data)
{
    (void)info; /* Never inspect the buffer, its metadata, or its timestamps. */
    MetaProbe *probe = data;
    MetaScope *scope = probe->scope;
    GObject *owner = g_weak_ref_get(&scope->owner);
    if (!owner) return GST_PAD_PROBE_OK; /* meta_stop owns removal now. */
    /* Retire the one-shot subscription before dropping a possibly last
     * reference to the plugin. Never race its removal against meta_stop. */
    g_mutex_lock(&scope->lock);
    scope->probes = g_list_remove(scope->probes, probe);
    g_mutex_unlock(&scope->lock);
    GstElement *element = gst_pad_get_parent_element(pad);
    if (element && GST_IS_VIDEO_FILTER(element)) {
        /* Serialized src push after negotiation. Use parsed info, never raw
         * caps or object names. The boxed configuration overrides n-threads. */
        GstVideoFilter *filter = GST_VIDEO_FILTER(element);
        const GstVideoInfo *in = &filter->in_info, *out = &filter->out_info;
        if (meta_valid(in) && meta_valid(out)) {
            guint request = 1;
            GstStructure *config = NULL;
            g_object_get(element, "n-threads", &request, "converter-config", &config, NULL);
            if (config) {
                request = 1;
                gst_structure_get_uint(config, GST_VIDEO_CONVERTER_OPT_THREADS, &request);
            }
            GST_INFO("converter-meta in=%s size_in=%dx%d site_in=%u color_in=%u,%u,%u,%u "
                    "out=%s size_out=%dx%d site_out=%u color_out=%u,%u,%u,%u "
                    "passthrough=%d config=%d threads=%u cpus=%u",
                    META_INFO(in), META_INFO(out),
                    !!gst_base_transform_is_passthrough(GST_BASE_TRANSFORM(element)),
                    config != NULL, meta_enum(request, 254), meta_enum(g_get_num_processors(), 254));
            if (config) gst_structure_free(config);
        }
    }
    if (element) gst_object_unref(element);
    g_object_unref(owner);
    return GST_PAD_PROBE_REMOVE;
}
#undef META_INFO

static GstPadProbeReturn meta_event(GstPad *pad, GstPadProbeInfo *info, gpointer data)
{
    if (GST_EVENT_TYPE(GST_PAD_PROBE_INFO_EVENT(info)) != GST_EVENT_CAPS)
        return GST_PAD_PROBE_OK;
    MetaScope *scope = ((MetaProbe *)data)->scope;
    GObject *owner = g_weak_ref_get(&scope->owner);
    if (!owner) return GST_PAD_PROBE_OK;
    GstElement *element = gst_pad_get_parent_element(pad);
    if (element) {
        GstPad *src = gst_element_get_static_pad(element, "src");
        if (src) {
            meta_attach(scope, src, GST_PAD_PROBE_TYPE_BUFFER, meta_output);
            gst_object_unref(src);
        }
        gst_object_unref(element);
    }
    g_object_unref(owner);
    return GST_PAD_PROBE_OK;
}

static gboolean meta_added(GSignalInvocationHint *hint, guint n, const GValue *values, gpointer data)
{
    (void)hint;
    MetaScope *scope = data;
    GObject *owner = g_weak_ref_get(&scope->owner);
    if (!owner) return TRUE;
    GstElement *element = n == 2 ? g_value_get_object(&values[1]) : NULL;
    GstElementFactory *factory = element ? gst_element_get_factory(element) : NULL;
    const char *kind = factory ? GST_OBJECT_NAME(factory) : NULL;
    if (kind && (!strcmp(kind, "videoconvert") || !strcmp(kind, "videoconvertscale"))) {
        /* Input-only changes need not produce a new src CAPS event. */
        GstPad *sink = gst_element_get_static_pad(element, "sink");
        GstPad *src = gst_element_get_static_pad(element, "src");
        if (sink) {
            meta_attach(scope, sink, GST_PAD_PROBE_TYPE_EVENT_DOWNSTREAM, meta_event);
            gst_object_unref(sink);
        }
        if (src) {
            meta_attach(scope, src, GST_PAD_PROBE_TYPE_EVENT_DOWNSTREAM, meta_event);
            gst_object_unref(src);
        }
    }
    g_object_unref(owner);
    return TRUE;
}

static void meta_stop(gpointer data)
{
    typedef struct { GstPad *pad; gulong id; } Detach;
    MetaScope *scope = data;
    g_signal_remove_emission_hook(scope->signal, scope->hook);
    /* Never hold the list mutex over a GStreamer call that can run the
     * probe destroy notify. Pads being finalized remove their own hooks. */
    GArray *pending = g_array_new(FALSE, FALSE, sizeof(Detach));
    g_mutex_lock(&scope->lock);
    for (GList *l = scope->probes; l; l = l->next) {
        MetaProbe *probe = l->data;
        Detach d = {g_weak_ref_get(&probe->pad), probe->id};
        if (d.pad) g_array_append_val(pending, d);
    }
    g_mutex_unlock(&scope->lock);
    for (guint i = 0; i < pending->len; i++) {
        Detach d = g_array_index(pending, Detach, i);
        gst_pad_remove_probe(d.pad, d.id);
        gst_object_unref(d.pad);
    }
    g_array_unref(pending);
    meta_unref(scope);
}

static void meta_start(GObject *owner)
{
    GQuark key = g_quark_from_string("stratos-meta-scope");
    if (g_object_get_qdata(owner, key)) return;
    gpointer cls = g_type_class_ref(GST_TYPE_BIN);
    guint signal = g_signal_lookup("element-added", GST_TYPE_BIN);
    GSignalQuery q = {0};
    if (signal) g_signal_query(signal, &q);
    if (signal && !(q.signal_flags & G_SIGNAL_NO_HOOKS)) {
        MetaScope *scope = g_atomic_rc_box_new0(MetaScope);
        g_mutex_init(&scope->lock);
        g_weak_ref_init(&scope->owner, owner);
        scope->signal = signal;
        scope->hook = g_signal_add_emission_hook(signal, 0, meta_added,
                g_atomic_rc_box_acquire(scope), meta_unref);
        if (!g_object_replace_qdata(owner, key, NULL, scope, meta_stop, NULL))
            meta_stop(scope);
    }
    g_type_class_unref(cls);
}
#endif
