/* Host mock for the subset of NDK calls made by stratos_codec.c. */
#pragma once
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
typedef struct AMediaFormat {
    int32_t w, h, pitch, slice, color, l, t, r, b, range, standard, transfer;
    bool rect;
    unsigned crop_fields;
} AMediaFormat;
#define AMEDIAFORMAT_KEY_MIME "mime"
#define AMEDIAFORMAT_KEY_WIDTH "width"
#define AMEDIAFORMAT_KEY_HEIGHT "height"
#define AMEDIAFORMAT_KEY_COLOR_FORMAT "color-format"
#define AMEDIAFORMAT_KEY_STRIDE "stride"
#define AMEDIAFORMAT_KEY_SLICE_HEIGHT "slice-height"
#define AMEDIAFORMAT_KEY_COLOR_RANGE "color-range"
#define AMEDIAFORMAT_KEY_COLOR_STANDARD "color-standard"
#define AMEDIAFORMAT_KEY_COLOR_TRANSFER "color-transfer"
#define AMEDIAFORMAT_KEY_DISPLAY_CROP "crop"
static AMediaFormat *AMediaFormat_new(void)
{
    return calloc(1, sizeof(AMediaFormat));
}
static int AMediaFormat_delete(AMediaFormat *p)
{
    free(p);
    return 0;
}
static void AMediaFormat_setString(AMediaFormat *p, const char *k, const char *v)
{
    assert(p && !strcmp(k, "mime") && !strcmp(v, "video/avc"));
}
static void AMediaFormat_setInt32(AMediaFormat *p, const char *k, int value)
{
    if (!strcmp(k, "width"))
        p->w = value;
    else if (!strcmp(k, "height"))
        p->h = value;
    else if (!strcmp(k, "color-format"))
        p->color = value;
    else
        abort();
}
static bool AMediaFormat_getInt32(AMediaFormat *p, const char *k, int32_t *v)
{
    if (!strcmp(k, "width")) *v = p->w;
    else if (!strcmp(k, "height")) *v = p->h;
    else if (!strcmp(k, "stride")) *v = p->pitch;
    else if (!strcmp(k, "slice-height")) *v = p->slice;
    else if (!strcmp(k, "color-format")) *v = p->color;
    else if (!strcmp(k, "color-standard")) *v = p->standard;
    else if (!strcmp(k, "color-range")) *v = p->range;
    else if (!strcmp(k, "color-transfer")) *v = p->transfer;
    else if ((p->crop_fields & 1) && !strcmp(k, "crop-left")) *v = p->l;
    else if ((p->crop_fields & 2) && !strcmp(k, "crop-top")) *v = p->t;
    else if ((p->crop_fields & 4) && !strcmp(k, "crop-right")) *v = p->r;
    else if ((p->crop_fields & 8) && !strcmp(k, "crop-bottom")) *v = p->b;
    else return false;
    return true;
}

static bool AMediaFormat_getRect(AMediaFormat *p, const char *k, int32_t *l, int32_t *t, int32_t *r,
                                 int32_t *b)
{
    if (!strcmp(k, "crop") && p->rect) {
        *l = p->l;
        *t = p->t;
        *r = p->r;
        *b = p->b;
        return true;
    }
    return false;
}
