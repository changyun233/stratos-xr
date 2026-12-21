/* Audit Wine's automatic factory selection in a private GStreamer registry.
 * "emit" runs before setting the generated ranks; "check" runs in a fresh process. */
#include <gst/gst.h>
#include <stdio.h>
#include <string.h>

static gboolean has_raw(GstElementFactory *factory, const GstCaps *raw)
{
    for (const GList *i = gst_element_factory_get_static_pad_templates(factory); i; i = i->next) {
        GstStaticPadTemplate *pad = i->data;
        if (pad->direction == GST_PAD_SRC) {
            GstCaps *caps = gst_static_caps_get(&pad->static_caps);
            gboolean matches = gst_caps_can_intersect(caps, raw);
            gst_caps_unref(caps);
            if (matches) return TRUE;
        }
    }
    return FALSE;
}

int main(int argc, char **argv)
{
    gboolean emit = argc == 2 && !strcmp(argv[1], "emit");
    if (!emit && (argc != 2 || strcmp(argv[1], "check"))) return 2;
    gst_init(NULL, NULL);
    GstCaps *raw_video = gst_caps_new_empty_simple("video/x-raw");
    GstCaps *raw_audio = gst_caps_new_empty_simple("audio/x-raw");
    gst_caps_set_features(raw_video, 0, gst_caps_features_new_any());
    gst_caps_set_features(raw_audio, 0, gst_caps_features_new_any());
    GList *all = gst_registry_get_feature_list(gst_registry_get(), GST_TYPE_ELEMENT_FACTORY);
    const gchar *wma[] = {"avdec_wmav1", "avdec_wmav2", "avdec_wmapro", "avdec_aac"};
    GString *ranks = g_string_new("stratosh264dec:512");
    gboolean ok = TRUE, hardware = FALSE;
    unsigned disabled = 0, enabled_audio = 0;

    for (GList *it = all; it; it = it->next) {
        GstElementFactory *factory = it->data;
        GstPluginFeature *feature = GST_PLUGIN_FEATURE(factory);
        const char *name = gst_plugin_feature_get_name(feature);
        if (!gst_element_factory_list_is_type(factory, GST_ELEMENT_FACTORY_TYPE_DECODER)) continue;
        if (!strcmp(name, "stratosh264dec")) {
            hardware = gst_plugin_feature_get_rank(feature) >= GST_RANK_MARGINAL &&
                !g_strcmp0(gst_plugin_feature_get_plugin_name(feature), "stratos");
            continue;
        }
        const char *klass = gst_element_factory_get_metadata(factory, GST_ELEMENT_METADATA_KLASS);
        if (klass && !strstr(klass, "Video") && !strstr(klass, "Image") &&
                has_raw(factory, raw_audio) && !has_raw(factory, raw_video)) {
            if (gst_plugin_feature_get_rank(feature) >= GST_RANK_MARGINAL) enabled_audio++;
            continue;
        }
        if (strpbrk(name, ",:")) { ok = FALSE; break; }
        g_string_append_printf(ranks, ",%s:0", name);
        disabled++;
        if (!emit && gst_plugin_feature_get_rank(feature) != GST_RANK_NONE) {
            fprintf(stderr, "Non-audio decoder retained rank: %s\n", name);
            ok = FALSE;
        }
    }
    if (!hardware) { fputs("Missing Stratos AVC decoder\n", stderr); ok = FALSE; }
    if (emit) {
        for (guint i=0; i<3; i++) g_string_append_printf(ranks, ",%s:512", wma[i]);
        if (ok) puts(ranks->str);
    } else {
        for (guint i=0; i<G_N_ELEMENTS(wma); i++) {
            GstElementFactory *f = gst_element_factory_find(wma[i]);
            if (!f || gst_plugin_feature_get_rank(GST_PLUGIN_FEATURE(f)) < GST_RANK_MARGINAL) {
                fprintf(stderr, "Missing usable audio factory: %s\n", wma[i]);
                ok = FALSE;
            }
            if (f) gst_object_unref(f);
        }
        GstCaps *h264 = gst_caps_from_string("video/x-h264,parsed=true");
        GList *list = gst_element_factory_list_get_elements(GST_ELEMENT_FACTORY_TYPE_DECODER,GST_RANK_MARGINAL);
        GList *accept = gst_element_factory_list_filter(list, h264, GST_PAD_SINK, FALSE);
        GstCaps *wine_output = gst_caps_new_empty_simple("video/x-raw");
        GList *matches = gst_element_factory_list_filter(accept, wine_output, GST_PAD_SRC, FALSE);
        gst_caps_unref(wine_output);
        if (g_list_length(matches) != 1 || strcmp("stratosh264dec", gst_plugin_feature_get_name(matches->data))) {
            fputs("Wine AVC candidate list failed hardware-only audit\n", stderr);
            ok = FALSE;
        }
        gst_plugin_feature_list_free(matches);
        gst_plugin_feature_list_free(accept);
        gst_plugin_feature_list_free(list);
        gst_caps_unref(h264);
        if (ok) fprintf(stderr, "Wine AVC candidates=1 (stratosh264dec), audio factories=%u, excluded decoders=%u\n",
                        enabled_audio, disabled);
    }
    g_string_free(ranks, TRUE);
    gst_plugin_feature_list_free(all);
    gst_caps_unref(raw_audio);
    gst_caps_unref(raw_video);
    return ok ? 0 : 1;
}
