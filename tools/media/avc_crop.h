/* Optional fixed-configuration adapter for stratos_codec, Bionic in-process only. */
#ifndef STRATOS_AVC_CROP_H
#define STRATOS_AVC_CROP_H

#include "stratos_codec.h"

typedef struct AvcCrop AvcCrop;

/* Supply visible dimensions and a single Annex B SPS/PPS pair. On success
 * the arguments describe MediaCodec's configuration. Copy the returned CSD
 * before the first AU, and resend that copy after flush. The adapter and
 * decoder must be recreated together for any parameter set change.
 * The error string is static. NULL means success. */
const char *avc_crop_create(AvcCrop **out, int *width, int *height,
                            const uint8_t **csd, size_t *size);
void avc_crop_destroy(AvcCrop *crop);

/* Input is immutable, one complete Annex B AU. On success *data is either
 * unchanged or borrowed until the next call or destroy. Retry from the
 * caller's original AU after STRATOS_AGAIN. No PTS remapping is necessary
 * because every accepted picture references the same locked parameters. */
const char *avc_crop_prepare(AvcCrop *crop, const uint8_t **data, size_t *size);

/* Only pass a successfully validated, borrowed stratos_codec frame. Adjust
 * the visible view in place, retaining MediaCodec's source_crop_* metadata. */
const char *avc_crop_view(const AvcCrop *crop, StratosFrame *frame);
#endif
