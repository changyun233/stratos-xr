/* Synchronous, CPU-readable output from the PICO Qualcomm AVC hardware codec.
 * No decoder-by-MIME lookup: failure must propagate to the caller. */
#include "stratos_codec.h"

#include <media/NdkMediaCodec.h>
#include <media/NdkMediaFormat.h>
#include <stdbool.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef __ANDROID__
#include <android/api-level.h>
#include <dlfcn.h>
#include <pthread.h>
#endif

#define COMPONENT "c2.qti.avc.decoder"
enum { YUV420_PLANAR = 19, YUV420_SEMIPLANAR = 21, MAX_DIM = 16384 };

struct StratosCodec {
    AMediaCodec *codec;
    uint8_t *csd;
    size_t csd_size;
    bool started, send_csd, draining, eos;
    int debug;
    ssize_t held;
    char error[256];
};

static int debug_level(void)
{
    const char *value = getenv("STRATOS_CODEC_DEBUG");
    if (!value) return 0;
    return !strcmp(value, "2") ? 2 : !strcmp(value, "1");
}

#define TRACE(level, ...) do { \
    if (level) { fprintf(stderr, "stratos-codec: " __VA_ARGS__); fflush(stderr); } \
} while (0)

#ifdef __ANDROID__
static pthread_once_t binder_once = PTHREAD_ONCE_INIT;
static char binder_error[192];

/* Binder belongs to the process. Only enter here on explicit host request.
 * Keep the library loaded for the lifetime of the process and never join
 * the pool or change its size on a decoding thread. */
static void start_binder_once(void)
{
    int debug = debug_level();
    int api = android_get_device_api_level();
    TRACE(debug, "binder init api=%d\n", api);
    if (api < 29) {
        snprintf(binder_error, sizeof(binder_error), "Binder requires API 29+, got %d", api);
        return;
    }
    void *lib = dlopen("libbinder_ndk.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) {
        snprintf(binder_error, sizeof(binder_error), "libbinder_ndk unavailable: %.145s", dlerror());
        return;
    }
    bool (*started)(void) = (bool (*)(void))dlsym(lib, "ABinderProcess_isThreadPoolStarted");
    void (*start)(void) = (void (*)(void))dlsym(lib, "ABinderProcess_startThreadPool");
    if (started && started()) {
        TRACE(debug, "binder pool already started\n");
        return;
    }
    if (!start) {
        snprintf(binder_error, sizeof(binder_error), "ABinderProcess_startThreadPool unavailable");
        return;
    }
    TRACE(debug, "starting binder pool\n");
    start();
    if (started && !started())
        snprintf(binder_error, sizeof(binder_error), "Binder pool failed to start");
    TRACE(debug, "binder start returned, verified=%d\n", started != NULL && !binder_error[0]);
}
#endif

int stratos_codec_start_binder(char *err, size_t err_size)
{
#ifdef __ANDROID__
    pthread_once(&binder_once, start_binder_once);
    const char *reason = binder_error;
#else
    const char *reason = "Android Binder unavailable on this host";
#endif
    if (err && err_size) snprintf(err, err_size, "%s", reason);
    return *reason ? STRATOS_ERROR : STRATOS_OK;
}

static int fail(StratosCodec *s, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static int fail(StratosCodec *s, const char *fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    vsnprintf(s->error, sizeof(s->error), fmt, args);
    va_end(args);
    TRACE(s->debug, "error: %s\n", s->error);
    return STRATOS_ERROR;
}

const char *stratos_codec_error(const StratosCodec *s)
{
    return s ? s->error : "null AVC decoder";
}

const char *stratos_codec_name(const StratosCodec *s)
{
    return s ? COMPONENT : NULL;
}

static int release_frame(StratosCodec *s)
{
    if (s->held < 0) return STRATOS_OK;
    TRACE(s->debug > 1, "release output index=%zd\n", s->held);
    media_status_t status = AMediaCodec_releaseOutputBuffer(s->codec, (size_t)s->held, false);
    s->held = -1;
    return status == AMEDIA_OK ? STRATOS_OK : fail(s, "releaseOutputBuffer: %d", status);
}

void stratos_codec_destroy(StratosCodec *s)
{
    if (!s) return;
    TRACE(s->debug, "destroy\n");
    if (s->started) {
        release_frame(s);
        TRACE(s->debug, "stop\n");
        AMediaCodec_stop(s->codec);
    }
    if (s->codec) AMediaCodec_delete(s->codec);
    TRACE(s->debug, "destroy complete\n");
    free(s->csd);
    free(s);
}

static bool annex_b(const uint8_t *p, size_t n)
{
    if (!p || n < 4) return false;
    size_t i = 0;
    while (i < n && !p[i]) ++i;
    return i >= 2 && i < n - 1 && p[i] == 1 && !(p[i+1] & 0x80) && (p[i+1] & 31);
}

/* Android accepts SPS and PPS together in one AVC codec-config buffer. Each
 * parameter set must be prefixed by a four-byte start code, even after seek. */
static bool save_csd(StratosCodec *s, const uint8_t *csd, size_t n)
{
    if (!n) return true;
    if (n > 1024 * 1024 || !annex_b(csd, n)) return false;
    s->csd = malloc(2 * n);
    if (!s->csd) return false;
    bool sps = false, pps = false;
    size_t zeros = 0;
    for (size_t i = 0; i < n; ++i) {
        if (csd[i] == 1 && zeros >= 2) {
            if (i + 1 == n) return false;
            if (zeros == 2) s->csd[s->csd_size++] = 0;
            switch (csd[i+1] & 31) {
            case 7: sps = true; break;
            case 8: pps = true; break;
            default: return false;
            }
        }
        zeros = csd[i] ? 0 : zeros + 1;
        s->csd[s->csd_size++] = csd[i];
    }
    s->send_csd = true;
    return sps && pps;
}

StratosCodec *stratos_codec_create(int width, int height, const uint8_t *csd,
                                   size_t csd_size, char *err, size_t err_size)
{
    StratosCodec *s = calloc(1, sizeof(*s));
    if (err && err_size) *err = 0;
    if (!s) {
        if (err && err_size) snprintf(err, err_size, "AVC allocation failed");
        return NULL;
    }
    s->held = -1;
    s->debug = debug_level();
    TRACE(s->debug, "create %dx%d csd=%zu\n", width, height, csd_size);
    if (width < 1 || height < 1 || width > MAX_DIM || height > MAX_DIM ||
        !save_csd(s, csd, csd_size)) {
        fail(s, "Invalid AVC dimensions %dx%d or Annex B SPS/PPS", width, height);
        goto failed;
    }
    const char *binder = getenv("STRATOS_CODEC_BINDER");
    if (binder && !strcmp(binder, "1") &&
        stratos_codec_start_binder(s->error, sizeof(s->error)) != STRATOS_OK) goto failed;
    TRACE(s->debug, "createCodecByName(" COMPONENT ")\n");
    s->codec = AMediaCodec_createCodecByName(COMPONENT);
    if (!s->codec) {
        fail(s, "createCodecByName(" COMPONENT ") failed");
        goto failed;
    }
    char *name = NULL;
    TRACE(s->debug, "getName\n");
    media_status_t status = AMediaCodec_getName(s->codec, &name);
    bool verified = status == AMEDIA_OK && name && !strcmp(name, COMPONENT);
    if (!verified) fail(s, "getName: %d unexpected component %.96s", status, name ? name : "(null)");
    if (name) AMediaCodec_releaseName(s->codec, name);
    if (!verified) goto failed;

    AMediaFormat *fmt = AMediaFormat_new();
    if (!fmt) {
        fail(s, "AMediaFormat allocation failed");
        goto failed;
    }
    AMediaFormat_setString(fmt, AMEDIAFORMAT_KEY_MIME, "video/avc");
    AMediaFormat_setInt32(fmt, AMEDIAFORMAT_KEY_WIDTH, width);
    AMediaFormat_setInt32(fmt, AMEDIAFORMAT_KEY_HEIGHT, height);
    AMediaFormat_setInt32(fmt, AMEDIAFORMAT_KEY_COLOR_FORMAT, YUV420_SEMIPLANAR);
    TRACE(s->debug, "verified " COMPONENT ", configure\n");
    status = AMediaCodec_configure(s->codec, fmt, NULL, NULL, 0);
    AMediaFormat_delete(fmt);
    if (status != AMEDIA_OK) {
        fail(s, COMPONENT " configure %dx%d: %d", width, height, status);
        goto failed;
    }
    TRACE(s->debug, "start\n");
    status = AMediaCodec_start(s->codec);
    if (status != AMEDIA_OK) {
        fail(s, COMPONENT " start: %d", status);
        goto failed;
    }
    s->started = true;
    TRACE(s->debug, "started\n");
    return s;

failed:
    if (err && err_size) snprintf(err, err_size, "%s", s->error);
    stratos_codec_destroy(s);
    return NULL;
}

static int queue(StratosCodec *s, const uint8_t *p, size_t n, int64_t pts,
                 uint32_t flags, int64_t timeout)
{
    TRACE(s->debug > 1, "dequeue input timeout=%lld\n", (long long)timeout);
    ssize_t i = AMediaCodec_dequeueInputBuffer(s->codec, timeout);
    if (i == AMEDIACODEC_INFO_TRY_AGAIN_LATER) return STRATOS_AGAIN;
    if (i < 0) return fail(s, "dequeueInputBuffer: %zd", i);
    if (n) {
        size_t cap = 0;
        uint8_t *dst = AMediaCodec_getInputBuffer(s->codec, (size_t)i, &cap);
        if (!dst || n > cap) return fail(s, "Input AU size %zu, capacity %zu", n, cap);
        memcpy(dst, p, n);
    }
    TRACE(s->debug > 1, "queue input index=%zd size=%zu pts=%lld flags=%u\n", i, n, (long long)pts, flags);
    media_status_t status = AMediaCodec_queueInputBuffer(s->codec, (size_t)i, 0, n, (uint64_t)pts, flags);
    return status == AMEDIA_OK ? STRATOS_OK : fail(s, "queueInputBuffer flags=%u: %d", flags, status);
}

int stratos_codec_push(StratosCodec *s, const uint8_t *au, size_t size,
                       int64_t pts_us, int64_t timeout_us)
{
    if (!s || s->error[0]) return STRATOS_ERROR;
    if (timeout_us < 0 || !annex_b(au, size)) return fail(s, "Expected Annex B AU and finite timeout");
    if (s->draining || s->eos) return fail(s, "Flush required after drain");
    if (s->send_csd) {
        int ret = queue(s, s->csd, s->csd_size, 0, AMEDIACODEC_BUFFER_FLAG_CODEC_CONFIG, timeout_us);
        if (ret != STRATOS_OK) return ret;
        s->send_csd = false;
        timeout_us = 0;
    }
    return queue(s, au, size, pts_us, 0, timeout_us);
}

int stratos_codec_drain(StratosCodec *s, int64_t timeout_us)
{
    if (!s || s->error[0]) return STRATOS_ERROR;
    if (timeout_us < 0) return fail(s, "Negative drain timeout");
    if (s->draining) return STRATOS_OK;
    TRACE(s->debug, "drain\n");
    int ret = queue(s, NULL, 0, 0, AMEDIACODEC_BUFFER_FLAG_END_OF_STREAM, timeout_us);
    if (ret == STRATOS_OK) s->draining = true;
    return ret;
}

int stratos_codec_flush(StratosCodec *s)
{
    if (!s || s->error[0] || release_frame(s) != STRATOS_OK) return STRATOS_ERROR;
    TRACE(s->debug, "flush\n");
    media_status_t status = AMediaCodec_flush(s->codec);
    if (status != AMEDIA_OK) return fail(s, "flush: %d", status);
    s->send_csd = s->csd_size != 0;
    s->draining = s->eos = false;
    TRACE(s->debug, "flush complete\n");
    return STRATOS_OK;
}

static int integer(AMediaFormat *fmt, const char *key)
{
    int32_t value;
    return AMediaFormat_getInt32(fmt, key, &value) ? value : 0;
}

static bool read_crop(AMediaFormat *fmt, StratosFrame *f)
{
    int32_t l, t, r, b;
    if (!AMediaFormat_getRect(fmt, AMEDIAFORMAT_KEY_DISPLAY_CROP, &l, &t, &r, &b) &&
        !AMediaFormat_getRect(fmt, "crop", &l, &t, &r, &b)) {
        bool left = AMediaFormat_getInt32(fmt, "crop-left", &l);
        bool top = AMediaFormat_getInt32(fmt, "crop-top", &t);
        bool right = AMediaFormat_getInt32(fmt, "crop-right", &r);
        bool bottom = AMediaFormat_getInt32(fmt, "crop-bottom", &b);
        if (!left && !top && !right && !bottom) {
            l = t = 0;
            r = f->coded_width - 1;
            b = f->coded_height - 1;
        } else if (!(left && top && right && bottom)) return false;
    }
    f->source_crop_left = l;
    f->source_crop_top = t;
    f->source_crop_right = r;
    f->source_crop_bottom = b;
    if (l < 0 || t < 0 || (l & 1) || (t & 1) || l > r || t > b ||
        r >= MAX_DIM || b >= MAX_DIM) return false;
    /* Even an exact visible-size buffer cannot prove that a source crop
     * outside these bounds was applied. Never guess the pixel origin. */
    if (r >= f->coded_width || b >= f->coded_height) return false;
    f->crop_left = l;
    f->crop_top = t;
    f->crop_right = r;
    f->crop_bottom = b;
    f->width = r - l + 1;
    f->height = b - t + 1;
    return true;
}

/* Keep MediaCodec's output buffer borrowed. No extra full-frame copy or
 * interleaving conversion here. Only process explicitly linear 8-bit 4:2:0. */
static int planes(StratosCodec *s, StratosFrame *f, AMediaFormat *fmt,
                  const uint8_t *base, size_t bytes)
{
    int w = integer(fmt, AMEDIAFORMAT_KEY_WIDTH), h = integer(fmt, AMEDIAFORMAT_KEY_HEIGHT);
    int pitch = integer(fmt, AMEDIAFORMAT_KEY_STRIDE), slice = integer(fmt, AMEDIAFORMAT_KEY_SLICE_HEIGHT);
    int color = integer(fmt, AMEDIAFORMAT_KEY_COLOR_FORMAT);
    f->coded_width = w;
    f->coded_height = h;
    f->color_format = color;
    if (color != YUV420_SEMIPLANAR && color != YUV420_PLANAR)
        return fail(s, "Unsupported AVC layout 0x%x %dx%d stride=%d slice=%d bytes=%zu",
                    (unsigned)color, w, h, pitch, slice, bytes);
    if (w < 1 || h < 1 || w > MAX_DIM || h > MAX_DIM)
        return fail(s, "Invalid AVC dimensions %dx%d", w, h);
    /* Without explicit padding, accept only an exactly sized linear frame.
     * Bound all factors before multiplying, including on 32-bit hosts. */
    if (pitch < 0 || slice < 0 || pitch > MAX_DIM || slice > MAX_DIM)
        return fail(s, "Invalid AVC stride=%d slice=%d", pitch, slice);
    bool unspecified = !pitch || !slice;
    if (!pitch) pitch = w;
    if (!slice) slice = h;
    size_t y_size = (size_t)pitch * (size_t)slice;
    size_t uv_size = y_size / 2;
    if (pitch < w || slice < h || (pitch & 1) || (slice & 1) || y_size + uv_size > bytes ||
        ((unspecified || color == YUV420_PLANAR) && y_size + uv_size != bytes))
        return fail(s, "Ambiguous AVC layout 0x%x %dx%d stride=%d slice=%d bytes=%zu",
                    (unsigned)color, w, h, pitch, slice, bytes);
    if (!read_crop(fmt, f))
        return fail(s, "Invalid AVC crop %d,%d,%d,%d in %dx%d stride=%d slice=%d bytes=%zu",
                    f->source_crop_left, f->source_crop_top, f->source_crop_right, f->source_crop_bottom,
                    w, h, pitch, slice, bytes);
    f->slice_height = slice;
    f->color_standard = integer(fmt, AMEDIAFORMAT_KEY_COLOR_STANDARD);
    f->color_range = integer(fmt, AMEDIAFORMAT_KEY_COLOR_RANGE);
    f->color_transfer = integer(fmt, AMEDIAFORMAT_KEY_COLOR_TRANSFER);
    f->stride[0] = pitch;
    f->data[0] = base + (size_t)f->crop_top * (size_t)pitch + (size_t)f->crop_left;
    size_t uv_offset = (size_t)(f->crop_top / 2) * (size_t)pitch + (size_t)f->crop_left;
    if (color == YUV420_SEMIPLANAR) {
        f->format = STRATOS_NV12;
        f->stride[1] = pitch;
        f->data[1] = base + y_size + uv_offset;
    } else {
        f->format = STRATOS_I420;
        f->stride[1] = f->stride[2] = pitch / 2;
        f->data[1] = base + y_size + uv_offset / 2;
        f->data[2] = f->data[1] + uv_size / 2;
    }
    return STRATOS_OK;
}

int stratos_codec_pull(StratosCodec *s, StratosFrame *frame, int64_t timeout_us)
{
    if (!s || s->error[0]) return STRATOS_ERROR;
    if (!frame || timeout_us < 0) return fail(s, "Invalid AVC output request");
    *frame = (StratosFrame){0};
    if (release_frame(s) != STRATOS_OK) return STRATOS_ERROR;
    if (s->eos) return STRATOS_EOS;
    AMediaCodecBufferInfo info = {0};
    TRACE(s->debug > 1, "dequeue output timeout=%lld\n", (long long)timeout_us);
    ssize_t index = AMediaCodec_dequeueOutputBuffer(s->codec, &info, timeout_us);
    TRACE(s->debug > 1, "output index=%zd offset=%d size=%d pts=%lld flags=%u\n",
          index, info.offset, info.size, (long long)info.presentationTimeUs, info.flags);
    if (index == AMEDIACODEC_INFO_TRY_AGAIN_LATER || index == AMEDIACODEC_INFO_OUTPUT_BUFFERS_CHANGED ||
        index == AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED) return STRATOS_AGAIN;
    if (index < 0) return fail(s, "dequeueOutputBuffer: %zd", index);
    s->held = index;
    s->eos = (info.flags & AMEDIACODEC_BUFFER_FLAG_END_OF_STREAM) != 0;
    if (!info.size || (info.flags & AMEDIACODEC_BUFFER_FLAG_CODEC_CONFIG)) {
        if (release_frame(s) != STRATOS_OK) return STRATOS_ERROR;
        return s->eos ? STRATOS_EOS : STRATOS_AGAIN;
    }
    size_t cap = 0;
    const uint8_t *data = AMediaCodec_getOutputBuffer(s->codec, (size_t)index, &cap);
    /* NDK API <= 35 reports an unreliable offset. API 36 returns zero and
     * a valid capacity. Reject ambiguous offset/size instead of adding twice. */
    if (!data || info.offset || info.size < 0 || (size_t)info.size > cap)
        return fail(s, "Invalid AVC buffer offset=%d size=%d capacity=%zu", info.offset, info.size, cap);
    AMediaFormat *fmt = AMediaCodec_getBufferFormat(s->codec, (size_t)index);
    if (!fmt) return fail(s, "getBufferFormat failed");
    StratosFrame out = {.pts_us = info.presentationTimeUs};
    int ret = planes(s, &out, fmt, data, (size_t)info.size);
    AMediaFormat_delete(fmt);
    if (ret == STRATOS_OK) *frame = out;
    if (ret == STRATOS_OK)
        TRACE(s->debug > 1, "layout=0x%x coded=%dx%d pitch=%d slice=%d crop=%d,%d,%d,%d "
              "source=%d,%d,%d,%d color=%d,%d,%d\n",
              (unsigned)out.color_format, out.coded_width, out.coded_height, out.stride[0], out.slice_height,
              out.crop_left, out.crop_top, out.crop_right, out.crop_bottom,
              out.source_crop_left, out.source_crop_top, out.source_crop_right, out.source_crop_bottom,
              out.color_standard, out.color_range, out.color_transfer);
    return ret;
}
