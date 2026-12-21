/* Registry-only preflight; no decoding or MediaCodec startup. */
#include <gst/gst.h>
#include <gst/audio/gstaudiodecoder.h>
#include <gst/video/gstvideodecoder.h>
#include <stdio.h>
#include <string.h>

static int failure(const char *message, const char *name)
{
    fprintf(stderr, "Registry rejected: %s: %s\n", message, name);
    return 1;
}

int main(void)
{
    static const char *const audio_names[] = {
        "avdec_wmav1", "avdec_wmav2", "avdec_wmapro", "avdec_aac"
    };
    static const char *const forbidden[] = {
        "avdec_h264", "openh264dec", "avdec_hevc", "avdec_wmv3", "avdec_vp9", "avdec_av1"
    };
    unsigned audio = 0;
    gst_init(NULL, NULL);
    GstRegistry *registry = gst_registry_get();
    GstPlugin *libav = gst_registry_find_plugin(registry, "libav");
    if (libav) return failure("unrestricted plugin visible", "libav");
    GList *factories = gst_registry_get_feature_list(registry, GST_TYPE_ELEMENT_FACTORY);
    for (GList *i = factories; i; i = i->next) {
        GstPluginFeature *feature = i->data;
        const char *name = gst_plugin_feature_get_name(feature);
        const char *owner = gst_plugin_feature_get_plugin_name(feature);
        const char *klass = gst_element_factory_get_metadata(GST_ELEMENT_FACTORY(feature), GST_ELEMENT_METADATA_KLASS);
        if (!g_strcmp0(owner, "stratosavaudio") || g_str_has_prefix(name, "avdec_")) {
            if (g_strcmp0(owner,"stratosavaudio")) return failure("unexpected libav factory owner",name);
            GstPluginFeature *loaded = gst_plugin_feature_load(feature);
            if (!loaded) return failure("audio feature cannot load",name);
            GType type = gst_element_factory_get_element_type(GST_ELEMENT_FACTORY(loaded));
            if (!g_type_is_a(type,GST_TYPE_AUDIO_DECODER)) return failure("non-audio factory",name);
            gst_object_unref(loaded);
            audio++;
        }
        if (klass && strstr(klass,"Decoder") && (strstr(klass,"Video") || strstr(klass,"Image")) &&
                (strcmp(name,"stratosh264dec") || g_strcmp0(owner,"stratos")))
            return failure("unexpected video or image decoder",name);
    }
    gst_plugin_feature_list_free(factories);
    for (guint i=0; i<G_N_ELEMENTS(forbidden); i++) {
        GstElement *element = gst_element_factory_make(forbidden[i],NULL);
        if (element) return failure("explicit video decoder construction succeeded", forbidden[i]);
    }
    GstElement *hardware = gst_element_factory_make("stratosh264dec",NULL);
    if (!hardware || !GST_IS_VIDEO_DECODER(hardware)) return failure("cannot create hardware adapter","stratosh264dec");
    gst_object_unref(hardware);
    for (guint i=0; i<G_N_ELEMENTS(audio_names); i++) {
        GstElement *e = gst_element_factory_make(audio_names[i],NULL);
        if (!e || !GST_IS_AUDIO_DECODER(e)) return failure("missing audio decoder", audio_names[i]);
        gst_object_unref(e);
    }
    fprintf(stderr,"Strict AVC factory=stratosh264dec explicit_software_video=absent audio_factories=%u WMA1/WMA2/WMAPro/AAC=present\n",audio);
    return 0;
}
