/* Host-only adapter stub for testing the harness. It does not decode media. */
#include "stratos_codec.h"

#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct StratosCodec {
    uint8_t *pixels;
    int width, height;
    int64_t queue[8];
    size_t count;
    bool draining;
    const char *fault;
};

static bool fault(const StratosCodec *s, const char *name)
{
    return s->fault && !strcmp(s->fault, name);
}

int stratos_codec_start_binder(char *err, size_t err_size)
{
    (void)err;
    (void)err_size;
    return STRATOS_OK;
}

StratosCodec *stratos_codec_create(int width, int height, const uint8_t *csd,
                                  size_t csd_size, char *err, size_t err_size)
{
    (void)csd;
    (void)csd_size;
    const char *mode = getenv("HWCODEC_TEST_FAULT");
    if (mode && !strcmp(mode, "unavailable")) {
        snprintf(err, err_size, "mock component unavailable");
        return NULL;
    }
    StratosCodec *s = calloc(1, sizeof(*s));
    if (!s)
        abort();
    s->width = width;
    s->height = height;
    s->fault = mode;
    s->pixels = calloc((size_t)width * (size_t)height * 3 / 2, 1);
    if (!s->pixels)
        abort();
    s->pixels[0] = fault(s, "pixels") ? 1 : 0;
    return s;
}

const char *stratos_codec_name(const StratosCodec *s)
{
    return fault(s, "component") ? "mock.unexpected.component" : "c2.qti.avc.decoder";
}

const char *stratos_codec_error(const StratosCodec *s)
{
    (void)s;
    return "mock codec invariant failed";
}

int stratos_codec_push(StratosCodec *s, const uint8_t *au, size_t size, int64_t pts_us, int64_t timeout_us)
{
    (void)au;
    (void)size;
    (void)timeout_us;
    if (s->draining)
        return STRATOS_ERROR;
    if (s->count == sizeof(s->queue) / sizeof(s->queue[0]))
        return STRATOS_AGAIN;
    s->queue[s->count++] = pts_us;
    return STRATOS_OK;
}

int stratos_codec_pull(StratosCodec *s, StratosFrame *frame, int64_t timeout_us)
{
    (void)timeout_us;
    if (!s->draining && s->count < 4)
        return STRATOS_AGAIN;
    if (!s->count)
        return STRATOS_EOS;
    size_t first = 0;
    for (size_t i = 1; i < s->count; ++i)
        if (s->queue[i] < s->queue[first])
            first = i;
    int64_t pts = s->queue[first];
    s->queue[first] = s->queue[--s->count];
    bool nv12 = s->width == 1920;
    size_t y_size = (size_t)s->width * (size_t)s->height;
    *frame = (StratosFrame){
        .data = {s->pixels, s->pixels + y_size, nv12 ? NULL : s->pixels + y_size + y_size / 4},
        .stride = {s->width, nv12 ? s->width : s->width / 2, s->width / 2},
        .width = s->width, .height = s->height, .pts_us = pts + fault(s, "pts"),
        .format = nv12 ? STRATOS_NV12 : STRATOS_I420,
        .color_standard = 1, .color_range = nv12 ? 1 : 2,
        .color_transfer = fault(s, "color-missing") ? 0 : 3,
        .crop_right = s->width - 1, .crop_bottom = s->height - 1,
        .coded_width = s->width,
        .coded_height = s->height + (nv12 ? 8 : 0), .slice_height = s->height,
        .color_format = nv12 ? 21 : 19,
        .source_crop_left = nv12 ? 0 : 32, .source_crop_top = nv12 ? 0 : 8,
        .source_crop_right = s->width - 1 + (nv12 ? 0 : 32),
        .source_crop_bottom = s->height - 1 + (nv12 ? 0 : 8),
    };
    return STRATOS_OK;
}

int stratos_codec_drain(StratosCodec *s, int64_t timeout_us)
{
    (void)timeout_us;
    s->draining = true;
    return STRATOS_OK;
}

int stratos_codec_flush(StratosCodec *s)
{
    s->draining = false;
    if (!fault(s, "stale"))
        s->count = 0;
    return STRATOS_OK;
}

void stratos_codec_destroy(StratosCodec *s)
{
    free(s->pixels);
    free(s);
}
