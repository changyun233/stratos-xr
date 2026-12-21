/* Adapter for gst-plugins-base 1.26.1. Operates on negotiated raw frames
 * only, after the normal GstVideoFilter maps the planes. No codec selection. */
static gboolean
stratos_match_frames (const GstVideoInfo *in, const GstVideoInfo *out)
{
  const GstVideoColorimetry src = { GST_VIDEO_COLOR_RANGE_16_235,
    GST_VIDEO_COLOR_MATRIX_BT709, GST_VIDEO_TRANSFER_BT709, GST_VIDEO_COLOR_PRIMARIES_BT709 };
  const GstVideoColorimetry dst = { GST_VIDEO_COLOR_RANGE_0_255,
    GST_VIDEO_COLOR_MATRIX_RGB, GST_VIDEO_TRANSFER_SRGB, GST_VIDEO_COLOR_PRIMARIES_BT709 };

  return GST_VIDEO_INFO_FORMAT (in) == GST_VIDEO_FORMAT_NV12 &&
      GST_VIDEO_INFO_FORMAT (out) == GST_VIDEO_FORMAT_BGRA &&
      in->width == 3840 && in->height == 2160 &&
      out->width == 3840 && out->height == 2160 &&
      in->interlace_mode == GST_VIDEO_INTERLACE_MODE_PROGRESSIVE &&
      out->interlace_mode == GST_VIDEO_INTERLACE_MODE_PROGRESSIVE &&
      in->views == 1 && out->views == 1 &&
      in->chroma_site == GST_VIDEO_CHROMA_SITE_MPEG2 &&
      out->chroma_site == GST_VIDEO_CHROMA_SITE_UNKNOWN &&
      gst_video_colorimetry_is_equal (&in->colorimetry, &src) &&
      gst_video_colorimetry_is_equal (&out->colorimetry, &dst);
}

/* Freeze eligibility from the options actually handed to the stock converter.
 * Leave explicit converter-config and all other partition layouts unchanged. */
static gboolean
stratos_match_options (const GstStructure *opts)
{
  guint threads;
  gint x, y, w, h, alpha, chroma, matrix, gamma, primaries, resample, dither;
  guint quant;
  gdouble value;
  if (!gst_structure_get (opts,
          GST_VIDEO_CONVERTER_OPT_THREADS, G_TYPE_UINT, &threads,
          GST_VIDEO_CONVERTER_OPT_DEST_X, G_TYPE_INT, &x,
          GST_VIDEO_CONVERTER_OPT_DEST_Y, G_TYPE_INT, &y,
          GST_VIDEO_CONVERTER_OPT_DEST_WIDTH, G_TYPE_INT, &w,
          GST_VIDEO_CONVERTER_OPT_DEST_HEIGHT, G_TYPE_INT, &h,
          GST_VIDEO_CONVERTER_OPT_DITHER_METHOD, GST_TYPE_VIDEO_DITHER_METHOD, &dither,
          GST_VIDEO_CONVERTER_OPT_DITHER_QUANTIZATION, G_TYPE_UINT, &quant,
          GST_VIDEO_CONVERTER_OPT_ALPHA_MODE, GST_TYPE_VIDEO_ALPHA_MODE, &alpha,
          GST_VIDEO_CONVERTER_OPT_ALPHA_VALUE, G_TYPE_DOUBLE, &value,
          GST_VIDEO_CONVERTER_OPT_CHROMA_MODE, GST_TYPE_VIDEO_CHROMA_MODE, &chroma,
          GST_VIDEO_CONVERTER_OPT_MATRIX_MODE, GST_TYPE_VIDEO_MATRIX_MODE, &matrix,
          GST_VIDEO_CONVERTER_OPT_GAMMA_MODE, GST_TYPE_VIDEO_GAMMA_MODE, &gamma,
          GST_VIDEO_CONVERTER_OPT_PRIMARIES_MODE, GST_TYPE_VIDEO_PRIMARIES_MODE, &primaries,
          GST_VIDEO_CONVERTER_OPT_CHROMA_RESAMPLER_METHOD, GST_TYPE_VIDEO_RESAMPLER_METHOD, &resample,
          NULL))
    return FALSE;
#ifdef STRATOS_GST_8
  if (threads != 0 || g_get_num_processors () != 8)
    return FALSE;
#else
  if (threads != 1)
    return FALSE;
#endif
  return x == 0 && y == 0 && w == 3840 && h == 2160 &&
      alpha == DEFAULT_PROP_ALPHA_MODE && value == DEFAULT_PROP_ALPHA_VALUE &&
      dither == DEFAULT_PROP_DITHER && quant == DEFAULT_PROP_DITHER_QUANTIZATION &&
      gamma == DEFAULT_PROP_GAMMA_MODE && primaries == DEFAULT_PROP_PRIMARIES_MODE &&
      resample == DEFAULT_PROP_CHROMA_RESAMPLER && chroma == DEFAULT_PROP_CHROMA_MODE &&
      matrix == DEFAULT_PROP_MATRIX_MODE;
}

static gboolean
stratos_raw_color (GstVideoFilter *filter, GstVideoConvertScalePrivate *p,
    GstVideoFrame *in, GstVideoFrame *out)
{
  guint64 count;

  if (p->gpu_disabled || !stratos_match_frames (&in->info, &out->info) ||
      GST_VIDEO_FRAME_IS_INTERLACED (in) || GST_VIDEO_FRAME_IS_INTERLACED (out))
    return FALSE;

  if (!p->gpu)
    p->gpu = stratos_gpu_new ();
  if (!p->gpu || !stratos_gpu_convert (p->gpu,
          GST_VIDEO_FRAME_PLANE_DATA (in, 0), GST_VIDEO_FRAME_PLANE_STRIDE (in, 0),
          GST_VIDEO_FRAME_PLANE_DATA (in, 1), GST_VIDEO_FRAME_PLANE_STRIDE (in, 1),
          GST_VIDEO_FRAME_PLANE_DATA (out, 0), GST_VIDEO_FRAME_PLANE_STRIDE (out, 0))) {
    if (p->gpu)
      stratos_gpu_free (p->gpu);
    p->gpu = NULL;
    p->gpu_disabled = TRUE;
    GST_WARNING ("Adreno color conversion unavailable");
    return FALSE;
  }
  GST_OBJECT_LOCK (filter);
  count = ++p->gpu_frames;
  GST_OBJECT_UNLOCK (filter);
  if (count == 1 || !(count % 120))
    GST_INFO ("Adreno color 3840x2160 NV12 BGRA frames=%" G_GUINT64_FORMAT, count);
  return TRUE;
}
