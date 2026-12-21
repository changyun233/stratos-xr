/* Diagnostic-only GstTracer. Observe fixed current caps on actual raw-video
 * buffer flow, once per caps object per pad. Never map the video payload. */
#include <gst/gst.h>
#include <gst/base/gstbasetransform.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

typedef GstTracer Mf4kCaps;
typedef GstTracerClass Mf4kCapsClass;
G_DEFINE_TYPE(Mf4kCaps, mf4k_caps, GST_TYPE_TRACER)
G_LOCK_DEFINE_STATIC(last_caps);
static GQuark caps_key, object_key;
static guint next_id;

static guint object_id(GstObject *object)
{
    if (!object) return 0;
    G_LOCK(last_caps);
    guint id = GPOINTER_TO_UINT(g_object_get_qdata(G_OBJECT(object),object_key));
    if (!id) {
        id = ++next_id;
        g_object_set_qdata(G_OBJECT(object),object_key,GUINT_TO_POINTER(id));
    }
    G_UNLOCK(last_caps);
    return id;
}

static void inspect_pad(GstPad *pad, GstBuffer *buffer)
{
    GstCaps *caps = gst_pad_get_current_caps(pad);
    if (!caps) return;
    if (!gst_caps_is_fixed(caps) ||
        !gst_structure_has_name(gst_caps_get_structure(caps,0), "video/x-raw")) goto done;
    G_LOCK(last_caps);
    gboolean seen = g_object_get_qdata(G_OBJECT(pad),caps_key) == caps;
    if (!seen) g_object_set_qdata_full(G_OBJECT(pad),caps_key,gst_caps_ref(caps),(GDestroyNotify)gst_caps_unref);
    G_UNLOCK(last_caps);
    if (!seen) {
        GstElement *element = gst_pad_get_parent_element(pad);
        if (!element) goto done;
        GstElementFactory *factory = gst_element_get_factory(element);
        GstMemory *memory = gst_buffer_n_memory(buffer) ? gst_buffer_peek_memory(buffer,0) : NULL;
        gchar *description = gst_caps_to_string(caps);
        int passthrough = GST_IS_BASE_TRANSFORM(element) ?
                          gst_base_transform_is_passthrough(GST_BASE_TRANSFORM(element)) : -1;
        GstObject *parent = gst_object_get_parent(GST_OBJECT(element));
        fprintf(stderr,"mf4k-pad pid=%d bin_id=%u element_id=%u factory=%s element=%s pad=%s direction=%s passthrough=%d memory=%s caps=%s\n",
            (int)getpid(),object_id(parent),object_id(GST_OBJECT(element)),
            factory ? GST_OBJECT_NAME(factory) : "private", GST_OBJECT_NAME(element),GST_OBJECT_NAME(pad),
            GST_PAD_IS_SRC(pad) ? "out" : "in",passthrough,
            memory && memory->allocator ? memory->allocator->mem_type : "unknown",description);
        if (parent) gst_object_unref(parent);
        g_free(description);
        gst_object_unref(element);
    }
done:
    gst_caps_unref(caps);
}

static void pushing(GstTracer *tracer, guint64 ts, GstPad *pad, GstBuffer *buffer)
{
    (void)tracer; (void)ts;
    inspect_pad(pad,buffer);
    GstPad *peer = gst_pad_get_peer(pad);
    if (peer) {
        inspect_pad(peer,buffer);
        gst_object_unref(peer);
    }
}
static void mf4k_caps_init(Mf4kCaps *self)
{
    gst_tracing_register_hook(GST_TRACER(self),"pad-push-pre",G_CALLBACK(pushing));
}
static void mf4k_caps_class_init(Mf4kCapsClass *klass)
{
    (void)klass;
    object_key = g_quark_from_static_string("stratos-mf4k-object-id");
    caps_key = g_quark_from_static_string("stratos-mf4k-last-raw-caps");
}
static gboolean plugin_init(GstPlugin *plugin)
{
    return gst_tracer_register(plugin,"mf4kcaps",mf4k_caps_get_type());
}
#define PACKAGE "stratos-mf4k-probe"
GST_PLUGIN_DEFINE(GST_VERSION_MAJOR,GST_VERSION_MINOR,mf4kcaps,
                  "Private negotiated raw-video caps tracer",plugin_init,"1","LGPL",PACKAGE,"https://gstreamer.freedesktop.org")
