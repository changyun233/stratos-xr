/* Synthetic Annex B headers only. No software decoder and no device access. */
#include "avc_crop.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

#ifdef TEST_GST_WRITER
#define GST_USE_UNSTABLE_API
#include <gst/codecparsers/gsth264bitwriter.h>
static int corrupt_write;
GstH264BitWriterResult __real_gst_h264_bit_writer_sps(const GstH264SPS *, gboolean, guint8 *, guint *);
GstH264BitWriterResult __wrap_gst_h264_bit_writer_sps(const GstH264SPS *sps, gboolean prefix,
                                                    guint8 *raw, guint *size)
{
    /* GStreamer 1.26 ORs new bits into external storage. Require clean
     * bytes even on a newer host that initializes its own destination. */
    for (guint i = 0; i < *size; ++i) assert(!raw[i]);
    GstH264BitWriterResult result = __real_gst_h264_bit_writer_sps(sps, prefix, raw, size);
    if (result == GST_H264_BIT_WRITER_OK && corrupt_write && !sps->frame_cropping_flag) {
        assert(*size > 10);
        if (corrupt_write == 1) raw[9] |= 0x70; /* stale crop bit */
        else raw[3] ^= 1; /* valid but changed level_idc */
    }
    return result;
}
#endif

#define START "\0\0\0\1"
#define SPS720 "\x67\x64\x00\x20\xac\xd3\x01\x50\x17\x70\x88\x44\xa5\xc0\x5a\x81\x01\x00\xa0\x00\x00\x03\x00\x20\x00\x00\x07\x81\xe3\x06\x27"
#define FULL720 "\x67\x64\x00\x20\xac\xd3\x01\x50\x17\x6c\x05\xa8\x10\x10\x0a\x00\x00\x03\x00\x02\x00\x00\x03\x00\x78\x1e\x30\x62\x70"
#define SPS1080 "\x67\x64\x00\x28\xac\xd3\x01\xe0\x08\x9f\x97\x01\x6e\x04\x04\x02\x80\x00\x00\x03\x00\x80\x00\x00\x1e\x07\x8c\x18\x9c"
#define PPS "\x68\xef\x86\xf2\xc0"
#define SLICE "\x65\x88\x84\x00\x8f\xd4\x4f\x05\x89\x63\xb0\xd9\x69\x52\x68\x08"
#define CSD START SPS720 START PPS
#define NEW START FULL720 START PPS
#define HD START SPS1080 START PPS
#define SIZE(x) (sizeof(x) - 1)

static AvcCrop *open_adapter(int hd)
{
    int width = hd ? 1920 : 1280, height = hd ? 1080 : 720;
    const uint8_t *data = (const uint8_t *)(hd ? HD : CSD), *orig = data;
    size_t n = hd ? SIZE(HD) : SIZE(CSD);
    AvcCrop *crop = NULL;
    const char *error = avc_crop_create(&crop, &width, &height, &data, &n);
    if (error) fprintf(stderr, "%s\n", error);
    assert(!error && crop);
    if (hd) assert(width == 1920 && height == 1080 && data == orig && n == SIZE(HD));
    else assert(width == 1344 && height == 736 && n == SIZE(NEW) && !memcmp(data, NEW, n));
    return crop;
}

static void reject_config(const void *p, size_t n)
{
    const uint8_t *data = p;
    size_t len = n;
    int width = 1280, height = 720;
    AvcCrop *crop = NULL;
    assert(avc_crop_create(&crop, &width, &height, &data, &len));
    assert(!crop && data == p && len == n && width == 1280 && height == 720);
}

static void test_headers(AvcCrop *crop)
{
#ifdef TEST_GST_WRITER
    for (corrupt_write = 1; corrupt_write <= 2; ++corrupt_write) reject_config(CSD, SIZE(CSD));
    corrupt_write = 0;
#endif
    for (size_t n = 0; n < SIZE(CSD) - 2; ++n) reject_config(CSD, n);
    reject_config(CSD, 65536);
    reject_config(HD, SIZE(HD));
    reject_config(CSD CSD, SIZE(CSD CSD));
    reject_config(START PPS START SPS720, SIZE(START PPS START SPS720));
    uint8_t bad[] = CSD;
    /* Set chroma_format_idc=2 and signal separate bit-depth / field-picture
     * variants without changing the profile byte. Reject on syntax itself. */
    bad[8] = 0xbc;
    reject_config(bad, SIZE(bad));
    bad[8] = 0xac;
    static const uint8_t ten_bit[] = START
        "\x67\x64\x00\x20\xa6\xcd\x30\x15\x01\x77\x08\x84\x4a\x5c\x05\xa8\x10"
        "\x10\x0a\x00\x00\x03\x00\x02\x00\x00\x03\x00\x78\x1e\x30\x62\x70" START PPS;
    static const uint8_t interlaced[] = START
        "\x67\x64\x00\x20\xac\xd3\x01\x50\x2e\x61\x10\x89\x4b\x80\xb5\x02\x02"
        "\x01\x40\x00\x00\x03\x00\x40\x00\x00\x0f\x03\xc6\x0c\x4e" START PPS;
    reject_config(ten_bit, SIZE(ten_bit));
    reject_config(interlaced, SIZE(interlaced));
    bad[5] = 110;
    reject_config(bad, SIZE(bad));
    bad[5] = 100;
    bad[4 + SIZE(SPS720) - 1] ^= 1;
    reject_config(bad, SIZE(bad));

#define AU(x) { (const uint8_t *)(x), SIZE(x) }
    const struct { const uint8_t *data; size_t n; } invalid[] = {
        AU(HD START SLICE), AU(START SPS720 START SPS720 START SLICE),
        AU(START "\x68\xef\x86\xf2\xd0" START SLICE), AU(START "\x6f\x80" START SLICE),
        AU(START "\xe5\x88"), AU(START "\x65\x00"), AU(START SLICE START PPS),
        AU(START SLICE START SLICE), AU(CSD), AU("x" START SLICE)
    };
    for (unsigned i = 0; i < sizeof(invalid)/sizeof(invalid[0]); ++i) {
        const uint8_t *p = invalid[i].data;
        size_t n = invalid[i].n;
        assert(avc_crop_prepare(crop, &p, &n));
        assert(p == invalid[i].data && n == invalid[i].n);
    }
    for (int retry = 0; retry < 2; ++retry) {
        const uint8_t *p = (const uint8_t *)(CSD START SLICE);
        size_t n = SIZE(CSD START SLICE);
        assert(!avc_crop_prepare(crop, &p, &n));
        assert(n == SIZE(NEW START SLICE) && !memcmp(p, NEW START SLICE, n));
    }
    const uint8_t *p = (const uint8_t *)("\0\0\1" SLICE), *orig = p;
    size_t n = SIZE("\0\0\1" SLICE);
    assert(!avc_crop_prepare(crop, &p, &n) && p == orig);
}

static void test_view(AvcCrop *crop, int format)
{
    enum { PITCH = 1408, SLICE_H = 768, Y = PITCH * SLICE_H };
    static uint8_t memory[Y * 3 / 2];
    int planar = format == STRATOS_I420;
    int chroma = planar ? PITCH / 2 : PITCH;
    StratosFrame f = { .width = 1344, .height = 736, .coded_width = 1344, .coded_height = 736,
        .slice_height = SLICE_H, .crop_right = 1343, .crop_bottom = 735, .source_crop_right = 1343,
        .source_crop_bottom = 735, .format = format, .stride = {PITCH, chroma, planar ? chroma : 0},
        .data = {memory, memory + Y, planar ? memory + Y + Y/4 : NULL},
        .pts_us = 9876, .color_standard = 1, .color_range = 2, .color_transfer = 3 };
    StratosFrame bad = f;
    bad.source_crop_left = 32;
    assert(avc_crop_view(crop, &bad) && bad.data[0] == memory);
    bad = f;
    bad.stride[1]--;
    assert(avc_crop_view(crop, &bad) && bad.data[0] == memory);
    bad = f;
    bad.width = 1280;
    assert(avc_crop_view(crop, &bad));
    assert(!avc_crop_view(crop, &f));
    assert(f.width == 1280 && f.height == 720 && f.crop_left == 32 && f.crop_top == 8);
    assert(f.crop_right == 1311 && f.crop_bottom == 727 && !f.source_crop_left && !f.source_crop_top);
    assert(f.pts_us == 9876 && f.color_standard == 1 && f.color_range == 2 && f.color_transfer == 3);
    assert(f.data[0] == memory + 8*PITCH + 32);
    assert(f.data[1] == memory + Y + 4*chroma + (planar ? 16 : 32));
    if (planar) assert(f.data[2] == f.data[1] + Y/4);
    assert(avc_crop_view(crop, &f));
}

/* Optional full-stream differential test, comparing payloads only. */
static void compare(AvcCrop *crop, const char *manifest, const char *original, const char *expected)
{
    FILE *m = fopen(manifest, "r"), *a = fopen(original, "rb"), *b = fopen(expected, "rb");
    assert(m && a && b);
    char line[128];
    assert(fgets(line, sizeof(line), m) && fgets(line, sizeof(line), m));
    uint8_t src[262144], dst[262144];
    for (int i = 0; i < 72; ++i) {
        size_t n, at;
        assert(fgets(line, sizeof(line), m) && sscanf(line, "%zu %zu", &at, &n) == 2);
        assert(n < sizeof(src) && fread(src, 1, n, a) == n);
        const uint8_t *p = src;
        const char *error = avc_crop_prepare(crop, &p, &n);
        if (error) fprintf(stderr, "AU %d: %s\n", i, error);
        assert(!error && n < sizeof(dst) && fread(dst, 1, n, b) == n && !memcmp(p, dst, n));
        if (i % 24 || original == expected) assert(p == src);
    }
    assert(fgetc(a) == EOF && fgetc(b) == EOF);
    fclose(a); fclose(b); fclose(m);
}

int main(int argc, char **argv)
{
    AvcCrop *crop = open_adapter(0), *hd = open_adapter(1);
    test_headers(crop);
    test_view(crop, STRATOS_I420);
    test_view(crop, STRATOS_NV12);
    if (argc == 6) {
        compare(crop, argv[1], argv[2], argv[3]);
        compare(hd, argv[4], argv[5], argv[5]);
        puts("PASS 144 Annex B AUs against the verified 720p rewrite and original 1080p");
    } else assert(argc == 1);
    avc_crop_destroy(crop);
    avc_crop_destroy(hd);
    puts("PASS AVC crop header, retry, switching, padded NV12/I420 and rejection checks");
    return 0;
}
