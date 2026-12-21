/* Host mock for the subset of NDK calls made by stratos_codec.c. */
#pragma once
#include "NdkMediaFormat.h"
typedef int media_status_t;
typedef struct AMediaCodec {
    int started;
    bool held;
} AMediaCodec;
typedef struct AMediaCodecBufferInfo {
    int32_t offset, size;
    int64_t presentationTimeUs;
    uint32_t flags;
} AMediaCodecBufferInfo;
enum {
    AMEDIA_OK = 0,
    AMEDIACODEC_BUFFER_FLAG_CODEC_CONFIG = 2,
    AMEDIACODEC_BUFFER_FLAG_END_OF_STREAM = 4,
    AMEDIACODEC_INFO_TRY_AGAIN_LATER = -1,
    AMEDIACODEC_INFO_OUTPUT_BUFFERS_CHANGED = -3,
    AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED = -2
};
/* Fixed synthetic payload and one outstanding output. No decoder is executed. */
static char *component = "c2.qti.avc.decoder";
static bool unavailable;
static uint8_t input[128], pixels[32 * 16 * 3 / 2];
static AMediaFormat layout;
static AMediaCodecBufferInfo output;
static int outputs_ready, inputs_ready, count_config, count_input, count_drain, count_release;
static uint64_t input_pts;
static AMediaCodec *AMediaCodec_createCodecByName(const char *name)
{
    assert(!strcmp(name, "c2.qti.avc.decoder"));
    return unavailable ? NULL : calloc(1, sizeof(AMediaCodec));
}
static int AMediaCodec_getName(AMediaCodec *c, char **p)
{
    assert(c);
    *p = component;
    return 0;
}
static void AMediaCodec_releaseName(AMediaCodec *c, char *p)
{
    assert(c && p == component);
}
static int AMediaCodec_configure(AMediaCodec *c, const AMediaFormat *fmt, void *surface, void *crypto,
                                 uint32_t flags)
{
    assert(!surface && !crypto && !flags && c && fmt->color == 21);
    return 0;
}
static int AMediaCodec_start(AMediaCodec *c)
{
    c->started = 1;
    return 0;
}
static int AMediaCodec_stop(AMediaCodec *c)
{
    assert(!c->held);
    c->started = 0;
    return 0;
}
static int AMediaCodec_delete(AMediaCodec *c)
{
    assert(!c->started);
    free(c);
    return 0;
}
static int AMediaCodec_flush(AMediaCodec *c)
{
    assert(!c->held && c->started);
    return 0;
}
static ssize_t AMediaCodec_dequeueInputBuffer(AMediaCodec *c, int64_t timeout)
{
    assert(c && timeout >= 0);
    return inputs_ready > 0 ? --inputs_ready : -1;
}
static uint8_t *AMediaCodec_getInputBuffer(AMediaCodec *c, size_t index, size_t *cap)
{
    assert(c && index < 10);
    *cap = sizeof(input);
    return input;
}
static int AMediaCodec_queueInputBuffer(AMediaCodec *c, size_t i, off_t off, size_t n, uint64_t pts,
                                        uint32_t flags)
{
    assert(c && i < 10 && !off);
    if (flags == 2) {
        static uint8_t expect[] = {0, 0, 0, 1, 0x67, 0x11, 0, 0, 0, 1, 0x68, 0x22};
        assert(n == sizeof(expect) && !memcmp(input, expect, n));
        count_config++;
    } else if (flags == 4) {
        assert(!n);
        count_drain++;
    } else {
        assert(n > 0);
        input_pts = pts;
        count_input++;
    }
    return 0;
}
static ssize_t AMediaCodec_dequeueOutputBuffer(AMediaCodec *c, AMediaCodecBufferInfo *info,
                                               int64_t timeout)
{
    assert(c && timeout >= 0 && !c->held);
    if (outputs_ready <= 0)
        return outputs_ready ? outputs_ready : -1;
    outputs_ready--;
    c->held = true;
    *info = output;
    return 11;
}
static uint8_t *AMediaCodec_getOutputBuffer(AMediaCodec *c, size_t i, size_t *cap)
{
    assert(c->held && i == 11);
    *cap = sizeof(pixels);
    return pixels;
}
static int AMediaCodec_releaseOutputBuffer(AMediaCodec *c, size_t i, bool render)
{
    assert(c->held && i == 11 && !render);
    c->held = false;
    count_release++;
    return 0;
}
static AMediaFormat *AMediaCodec_getBufferFormat(AMediaCodec *c, size_t i)
{
    assert(c->held && i == 11);
    AMediaFormat *p = AMediaFormat_new();
    *p = layout;
    return p;
}
