/* Standalone synthetic AVC hardware verification and throughput test. */
#define _POSIX_C_SOURCE 200809L
#include "stratos_codec.h"

#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>

#define REQUIRED_DECODER "c2.qti.avc.decoder"
#define SECOND_NS UINT64_C(1000000000)

enum { MAX_FRAMES = 512, MAX_STREAM = 64 * 1024 * 1024, PRIME_AUS = 12, BENCHMARK_PASSES = 3 };

struct packet { size_t offset, size; int64_t pts, dts; unsigned key; };
struct reference { int64_t pts; uint32_t crc[3]; };

struct fixture {
    int width, height, source_width, source_height;
    unsigned count, seek;
    int color[3];
    struct packet packets[MAX_FRAMES];
    struct reference frames[MAX_FRAMES];
    uint8_t *stream;
};

struct validation {
    unsigned crc_frames, missing_color_frames;
    int coded_width, coded_height, slice_height, format;
    int crop[4], source_crop[4], color[3];
};

static uint32_t crc_table[256];

static void die(const char *message)
{
    fprintf(stderr, "hwcodec-test: %s\n", message);
    exit(1);
}

static void codec_error(StratosCodec *codec, const char *operation)
{
    fprintf(stderr, "hwcodec-test: %s: %s\n", operation, stratos_codec_error(codec));
    stratos_codec_destroy(codec);
    exit(1);
}

static uint64_t ticks(clockid_t clock)
{
    struct timespec now;
    if (clock_gettime(clock, &now) || now.tv_sec < 0)
        die("clock_gettime failed");
    return (uint64_t)now.tv_sec * SECOND_NS + (uint64_t)now.tv_nsec;
}

static void load_fixture(struct fixture *f, const char *manifest, const char *bitstream)
{
    FILE *meta = fopen(manifest, "r");
    FILE *file = fopen(bitstream, "rb");
    if (!meta || !file || fseek(file, 0, SEEK_END))
        die("cannot open fixture files");
    long length = ftell(file);
    if (length < 1 || length > MAX_STREAM || fseek(file, 0, SEEK_SET))
        die("invalid fixture stream size");
    f->stream = malloc((size_t)length);
    if (!f->stream || fread(f->stream, 1, (size_t)length, file) != (size_t)length)
        die("cannot read fixture bitstream");
    fclose(file);

    char version[32];
    if (fscanf(meta, "%31s %d %d %u %u %d %d %d", version, &f->width, &f->height, &f->count, &f->seek,
               &f->color[0], &f->color[1], &f->color[2]) != 8 || strcmp(version, "STRATOS-H264-1") ||
        !((f->width == 1280 && f->height == 720) || (f->width == 1920 && f->height == 1080)) ||
        f->count > MAX_FRAMES || f->seek <= PRIME_AUS || f->seek >= f->count ||
        f->color[0] != 1 || (f->color[1] != 1 && f->color[1] != 2) || f->color[2] != 3)
        die("invalid fixture header");
    /* Fixture SPS sizes before cropping. A compact output buffer can report
     * only the visible geometry even while retaining the SPS crop rectangle. */
    f->source_width = f->width == 1280 ? 1344 : 1920;
    f->source_height = f->width == 1280 ? 736 : 1088;

    size_t offset = 0;
    bool reordered = false;
    for (unsigned i = 0; i < f->count; ++i) {
        struct packet *p = &f->packets[i];
        if (fscanf(meta, "%zu %zu %" SCNd64 " %" SCNd64 " %u", &p->offset, &p->size, &p->pts, &p->dts, &p->key) != 5 ||
            p->offset != offset || !p->size || p->size > (size_t)length - offset || p->pts < 0 || p->key > 1 ||
            (i && p->dts <= f->packets[i - 1].dts))
            die("invalid fixture access unit");
        if (i && p->pts < f->packets[i - 1].pts)
            reordered = true;
        offset += p->size;
    }
    if (!reordered || offset != (size_t)length || !f->packets[0].key || !f->packets[f->seek].key)
        die("fixture must contain reordered frames and a seek keyframe");

    for (unsigned i = 0; i < f->count; ++i) {
        struct reference *frame = &f->frames[i];
        if (fscanf(meta, "%" SCNd64 " %" SCNx32 " %" SCNx32 " %" SCNx32, &frame->pts,
                   &frame->crc[0], &frame->crc[1], &frame->crc[2]) != 4 ||
            (i && frame->pts <= f->frames[i - 1].pts))
            die("invalid reference frame");
        unsigned matches = 0;
        for (unsigned j = 0; j < f->count; ++j)
            if (f->packets[j].pts == frame->pts && (i < f->seek) == (j < f->seek))
                ++matches;
        if (matches != 1)
            die("reference timestamps do not match the seekable stream");
    }
    char extra;
    if (fscanf(meta, " %c", &extra) != EOF || ferror(meta))
        die("unexpected data after fixture reference frames");
    fclose(meta);
}

static void init_crc(void)
{
    for (uint32_t n = 0; n < 256; ++n) {
        uint32_t value = n;
        for (int bit = 0; bit < 8; ++bit)
            value = (value >> 1) ^ (value & 1 ? UINT32_C(0xedb88320) : 0);
        crc_table[n] = value;
    }
}

static uint32_t plane_crc(const uint8_t *data, int stride, int width, int height, int step)
{
    uint32_t crc = UINT32_MAX;
    for (int y = 0; y < height; ++y) {
        const uint8_t *row = data + (size_t)y * (size_t)stride;
        for (int x = 0; x < width; ++x)
            crc = (crc >> 8) ^ crc_table[(crc ^ row[(size_t)x * (size_t)step]) & 255];
    }
    return crc ^ UINT32_MAX;
}

static void check_frame(const struct fixture *f, const StratosFrame *frame, unsigned index,
                        struct validation *validation)
{
    if (index >= f->count || frame->pts_us != f->frames[index].pts)
        die("unexpected presentation timestamp or frame count");
    if (frame->width != f->width || frame->height != f->height || frame->crop_left < 0 || frame->crop_top < 0 ||
        frame->crop_right >= frame->coded_width || frame->crop_bottom >= frame->slice_height ||
        (int64_t)frame->crop_right - frame->crop_left + 1 != f->width ||
        (int64_t)frame->crop_bottom - frame->crop_top + 1 != f->height)
        die("unexpected visible dimensions or crop");
    if (frame->source_crop_left < 0 || frame->source_crop_top < 0 ||
        frame->source_crop_right >= f->source_width || frame->source_crop_bottom >= f->source_height ||
        (int64_t)frame->source_crop_right - frame->source_crop_left + 1 != f->width ||
        (int64_t)frame->source_crop_bottom - frame->source_crop_top + 1 != f->height)
        die("unexpected coded-frame crop metadata");

    bool nv12 = frame->format == STRATOS_NV12;
    int chroma_width = f->width / 2;
    if ((frame->format != STRATOS_I420 && !nv12) || !frame->data[0] || !frame->data[1] ||
        frame->stride[0] <= frame->crop_right ||
        (nv12 && frame->stride[1] <= frame->crop_right) ||
        (!nv12 && (!frame->data[2] || frame->stride[1] <= frame->crop_right / 2 || frame->stride[2] <= frame->crop_right / 2)))
        die("invalid linear 4:2:0 frame");

    int color[3] = {frame->color_standard, frame->color_range, frame->color_transfer};
    bool missing = false;
    for (unsigned plane = 0; plane < 3; ++plane) {
        if (!color[plane])
            missing = true;
        else if (color[plane] != f->color[plane])
            die("decoder color metadata disagrees with the sample VUI");
    }
    if (!validation)
        return;
    if (missing)
        ++validation->missing_color_frames;
    validation->coded_width = frame->coded_width;
    validation->coded_height = frame->coded_height;
    validation->slice_height = frame->slice_height;
    validation->format = frame->color_format;
    validation->crop[0] = frame->crop_left;
    validation->crop[1] = frame->crop_top;
    validation->crop[2] = frame->crop_right;
    validation->crop[3] = frame->crop_bottom;
    validation->source_crop[0] = frame->source_crop_left;
    validation->source_crop[1] = frame->source_crop_top;
    validation->source_crop[2] = frame->source_crop_right;
    validation->source_crop[3] = frame->source_crop_bottom;
    memcpy(validation->color, color, sizeof(color));

    uint32_t actual[3];
    actual[0] = plane_crc(frame->data[0], frame->stride[0], f->width, f->height, 1);
    actual[1] = plane_crc(frame->data[1], frame->stride[1], chroma_width, f->height / 2, nv12 ? 2 : 1);
    actual[2] = plane_crc(nv12 ? frame->data[1] + 1 : frame->data[2], nv12 ? frame->stride[1] : frame->stride[2],
                          chroma_width, f->height / 2, nv12 ? 2 : 1);
    for (unsigned plane = 0; plane < 3; ++plane)
        if (actual[plane] != f->frames[index].crc[plane]) {
            fprintf(stderr, "hwcodec-test: visible frame CRC differs at frame %u, plane %u\n", index, plane);
            exit(1);
        }
    ++validation->crc_frames;
}

static int push(StratosCodec *codec, const struct fixture *f, unsigned index)
{
    const struct packet *p = &f->packets[index];
    int ret = stratos_codec_push(codec, f->stream + p->offset, p->size, p->pts, 0);
    if (ret != STRATOS_OK && ret != STRATOS_AGAIN)
        codec_error(codec, "push access unit");
    return ret;
}

static unsigned decode(StratosCodec *codec, const struct fixture *f, unsigned start, struct validation *validation)
{
    unsigned input = start, expected = start;
    bool eos = false;
    uint64_t deadline = ticks(CLOCK_MONOTONIC) + 30 * SECOND_NS;
    while (ticks(CLOCK_MONOTONIC) < deadline) {
        bool progressed = false;
        if (input < f->count) {
            if (push(codec, f, input) == STRATOS_OK) {
                ++input;
                progressed = true;
            }
        } else if (!eos) {
            int ret = stratos_codec_drain(codec, 0);
            if (ret != STRATOS_OK && ret != STRATOS_AGAIN)
                codec_error(codec, "queue EOS");
            progressed = eos = ret == STRATOS_OK;
        }
        StratosFrame frame;
        int ret = stratos_codec_pull(codec, &frame, progressed ? 0 : 5000);
        if (ret == STRATOS_OK) {
            check_frame(f, &frame, expected, validation);
            ++expected;
        } else if (ret == STRATOS_EOS) {
            if (!eos || expected != f->count)
                die("unexpected EOS or missing reordered output");
            return expected - start;
        } else if (ret != STRATOS_AGAIN) {
            codec_error(codec, "pull output frame");
        }
    }
    fprintf(stderr, "hwcodec-test: decoder timed out before EOS, phase=%s submitted=%u output=%u eos_queued=%d\n",
            start ? "seek" : validation ? "verify" : "throughput", input - start, expected - start, eos);
    stratos_codec_destroy(codec);
    exit(1);
    return 0;
}

static void flush(StratosCodec *codec)
{
    if (stratos_codec_flush(codec) != STRATOS_OK)
        codec_error(codec, "flush");
    StratosFrame discarded;
    if (stratos_codec_pull(codec, &discarded, 0) != STRATOS_AGAIN)
        codec_error(codec, "unexpected queued output after flush");
}

static void prime_for_seek(StratosCodec *codec, const struct fixture *f)
{
    unsigned input = 0, output = 0;
    uint64_t deadline = ticks(CLOCK_MONOTONIC) + 10 * SECOND_NS;
    while (input < PRIME_AUS || !output) {
        if (ticks(CLOCK_MONOTONIC) >= deadline)
            die("decoder timed out while priming seek");
        if (input < PRIME_AUS && push(codec, f, input) == STRATOS_OK) {
            ++input;
            continue;
        }
        StratosFrame frame;
        int ret = stratos_codec_pull(codec, &frame, 5000);
        if (ret == STRATOS_OK) {
            check_frame(f, &frame, output, NULL);
            ++output;
        } else if (ret != STRATOS_AGAIN) {
            codec_error(codec, "prime pending frames");
        }
    }
}

int main(int argc, char **argv)
{
    if (argc != 3)
        die("usage: stratos-hwcodec-test sample.fixture sample.h264");
    struct fixture f;
    load_fixture(&f, argv[1], argv[2]);
    init_crc();
    char reason[256];
    if (stratos_codec_start_binder(reason, sizeof(reason)) != STRATOS_OK) {
        fprintf(stderr, "hwcodec-test: required Binder setup unavailable: %s\n", reason);
        free(f.stream);
        return 2;
    }
    StratosCodec *codec = stratos_codec_create(f.width, f.height, NULL, 0, reason, sizeof(reason));
    if (!codec) {
        fprintf(stderr, "hwcodec-test: required hardware decoder unavailable: %s\n", reason);
        free(f.stream);
        return 2;
    }
    const char *name = stratos_codec_name(codec);
    if (!name || strcmp(name, REQUIRED_DECODER))
        codec_error(codec, "unexpected decoder component");

    struct validation validation = {0};
    unsigned full = decode(codec, &f, 0, &validation);
    flush(codec);
    prime_for_seek(codec, &f);
    flush(codec);
    unsigned seek = decode(codec, &f, f.seek, &validation);

    unsigned frames = 0;
    uint64_t wall_start = ticks(CLOCK_MONOTONIC);
    uint64_t cpu_start = ticks(CLOCK_PROCESS_CPUTIME_ID);
    for (unsigned i = 0; i < BENCHMARK_PASSES; ++i) {
        flush(codec);
        frames += decode(codec, &f, 0, NULL);
    }
    uint64_t cpu = ticks(CLOCK_PROCESS_CPUTIME_ID) - cpu_start;
    uint64_t wall = ticks(CLOCK_MONOTONIC) - wall_start;
    struct rusage usage;
    if (!wall || getrusage(RUSAGE_SELF, &usage))
        die("cannot report decoder timing or memory");
    stratos_codec_destroy(codec);
    free(f.stream);

    printf("{\"verdict\":\"%s\",\"decoder\":\"%s\",\"width\":%d,\"height\":%d,"
           "\"source_coded_width\":%d,\"source_coded_height\":%d,"
           "\"coded_width\":%d,\"coded_height\":%d,\"slice_height\":%d,\"color_format\":%d,"
           "\"crop\":[%d,%d,%d,%d],\"source_crop\":[%d,%d,%d,%d],\"color\":[%d,%d,%d],\"missing_color_frames\":%u,"
           "\"full_crc_frames\":%u,\"seek_crc_frames\":%u,\"total_crc_frames\":%u,"
           "\"benchmark_passes\":%u,\"benchmark_frames\":%u,\"fps\":%.3f,"
           "\"wall_ns\":%" PRIu64 ",\"process_cpu_ns\":%" PRIu64 ",\"process_maxrss_kib\":%ld}\n",
           validation.missing_color_frames ? "unverified-color" : "pass", REQUIRED_DECODER, f.width, f.height,
           f.source_width, f.source_height,
           validation.coded_width, validation.coded_height, validation.slice_height, validation.format,
           validation.crop[0], validation.crop[1], validation.crop[2], validation.crop[3],
           validation.source_crop[0], validation.source_crop[1], validation.source_crop[2], validation.source_crop[3],
           validation.color[0], validation.color[1], validation.color[2], validation.missing_color_frames,
           full, seek, validation.crc_frames, (unsigned)BENCHMARK_PASSES, frames, (double)frames * (double)SECOND_NS / (double)wall,
           wall, cpu, usage.ru_maxrss);
    return validation.missing_color_frames ? 2 : 0;
}
