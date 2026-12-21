/* In-process Bionic API. Keep one serialized owner per decoder. */
#ifndef STRATOS_CODEC_H
#define STRATOS_CODEC_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct StratosCodec StratosCodec;
enum { STRATOS_ERROR = -1, STRATOS_OK = 0, STRATOS_AGAIN = 1, STRATOS_EOS = 2 };
enum { STRATOS_I420 = 1, STRATOS_NV12 = 2 };

typedef struct StratosFrame {
    /* Already cropped. I420 uses Y/U/V, NV12 uses Y/UV. Strides are bytes. */
    const uint8_t *data[3];
    int stride[3];
    int width, height;
    int64_t pts_us;
    int format;
    /* Android color metadata, zero if unspecified. Crop ends are inclusive. */
    int color_standard, color_range, color_transfer;
    /* Visible rectangle within the returned buffer, before adjusting data[]. */
    int crop_left, crop_top, crop_right, crop_bottom;
    /* MediaCodec dimensions, not necessarily the original AVC coded size. */
    int coded_width, coded_height, slice_height;
    int color_format;
    /* Original decoder metadata. May refer to the pre-cropped source image. */
    int source_crop_left, source_crop_top, source_crop_right, source_crop_bottom;
} StratosFrame;

/* Standalone native program entry point, before creating the first codec.
 * API 29+ system Binder symbols are resolved at runtime. Do not use from
 * Android app processes or hosts that manage Binder polling themselves.
 * A standalone Wine host may request this explicitly via STRATOS_CODEC_BINDER=1.
 * STRATOS_CODEC_DEBUG=1 logs lifecycle, 2 also logs per-buffer calls to stderr. */
int stratos_codec_start_binder(char *err, size_t err_size);

/* Visible dimensions. Supply Annex B SPS/PPS here, or in the first AU following
 * creation and every flush. Only the named Qualcomm hardware decoder is used. */
StratosCodec *stratos_codec_create(int width, int height, const uint8_t *csd,
                                   size_t csd_size, char *err, size_t err_size);
const char *stratos_codec_name(const StratosCodec *codec);
const char *stratos_codec_error(const StratosCodec *codec);

/* Nonnegative timeouts in microseconds. Zero polls. One complete Annex B access
 * unit per push. The caller retains the input. On AGAIN, pull and retry the
 * same input or drain request. On ERROR, report stratos_codec_error and destroy. */
int stratos_codec_push(StratosCodec *codec, const uint8_t *au, size_t size,
                       int64_t pts_us, int64_t timeout_us);
/* Only OK returns a frame. Borrowed planes expire at the NEXT pull, flush or
 * destroy, even when that pull returns AGAIN. Copy before handing to another thread. */
int stratos_codec_pull(StratosCodec *codec, StratosFrame *frame, int64_t timeout_us);
/* Queue EOS, then keep pulling until STRATOS_EOS. Flush before submitting more. */
int stratos_codec_drain(StratosCodec *codec, int64_t timeout_us);
int stratos_codec_flush(StratosCodec *codec);
void stratos_codec_destroy(StratosCodec *codec);

#ifdef __cplusplus
}
#endif
#endif
