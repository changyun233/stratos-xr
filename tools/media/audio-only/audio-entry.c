/* LGPL-2.1-or-later. Private entry point for GStreamer's upstream audio decoder. */
#include "gstav.h"
#include <libavutil/error.h>

GST_DEBUG_CATEGORY(ffmpeg_debug);
static GMutex open_lock;

int gst_ffmpeg_avcodec_open(AVCodecContext *ctx, const AVCodec *codec)
{
    int result;
    if (!codec || codec->type != AVMEDIA_TYPE_AUDIO || !av_codec_is_decoder(codec))
        return AVERROR(EINVAL);
    g_mutex_lock(&open_lock);
    result = avcodec_open2(ctx, codec, NULL);
    g_mutex_unlock(&open_lock);
    return result;
}

static gboolean init(GstPlugin *plugin)
{
    GST_DEBUG_CATEGORY_INIT(ffmpeg_debug, "stratosavaudio", 0, "Stratos libav audio decoders");
    if ((avcodec_version() >> 16) != LIBAVCODEC_VERSION_MAJOR) return FALSE;
    return gst_ffmpegauddec_register(plugin);
}

GST_PLUGIN_DEFINE(GST_VERSION_MAJOR, GST_VERSION_MINOR, stratosavaudio,
        "FFmpeg audio decoders", init, "1.26.1-stratos.1", "LGPL", "StratosXR",
        "https://github.com/changyun233/stratos-xr")
