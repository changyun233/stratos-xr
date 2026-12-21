/* Run tests/test-stratos-codec.sh. No media backend, Wine, or Android required. */
#include "../../tools/media/stratos_codec.c"
#include <limits.h>
static const uint8_t csd[] = {0, 0, 1, 0x67, 0x11, 0, 0, 0, 1, 0x68, 0x22};
static const uint8_t au[] = {0, 0, 0, 1, 0x65, 0x11, 0xaa};
static char err[256];
static StratosCodec *open_codec(void)
{
    return stratos_codec_create(16, 8, csd, sizeof(csd), err, sizeof(err));
}

/* QTI can report a source crop outside a tight 720p buffer. The source
 * origin cannot be established from those dimensions. Fail closed. */
static void compact_crop(void)
{
    const size_t bytes = 1280 * 720 * 3 / 2;
    uint8_t *data = calloc(1, bytes + 4096);
    assert(data);
    AMediaFormat fmt = {.w = 1280, .h = 720, .pitch = 1280, .slice = 720, .color = 21,
                        .l = 32, .t = 8, .r = 1311, .b = 727, .rect = true};
    StratosFrame frame = {0};
    StratosCodec state = {0};
    assert(planes(&state, &frame, &fmt, data, bytes) == STRATOS_ERROR);
    assert(!frame.data[0] && !frame.data[1]);
    assert(strstr(state.error, "Invalid AVC crop 32,8,1311,727"));
    assert(frame.source_crop_left == 32 && frame.source_crop_top == 8 &&
           frame.source_crop_right == 1311 && frame.source_crop_bottom == 727);
    assert(planes(&state, &frame, &fmt, data, bytes + 1) == STRATOS_ERROR);
    fmt.pitch = 1282;
    assert(planes(&state, &frame, &fmt, data, 1282 * 720 * 3 / 2) == STRATOS_ERROR);
    fmt.pitch = 1280;
    fmt.slice = 722;
    assert(planes(&state, &frame, &fmt, data, 1280 * 722 * 3 / 2) == STRATOS_ERROR);
    fmt.slice = 0;
    assert(planes(&state, &frame, &fmt, data, bytes) == STRATOS_ERROR);
    fmt.slice = 720;
    fmt.r = 1310;
    assert(planes(&state, &frame, &fmt, data, bytes) == STRATOS_ERROR);
    fmt.r = 1311;
    fmt.b = 728;
    assert(planes(&state, &frame, &fmt, data, bytes) == STRATOS_ERROR);
    free(data);
}

int main(void)
{
    compact_crop();
    unavailable = true;
    assert(!open_codec() && err[0]);
    unavailable = false;
    component = "c2.android.avc.decoder";
    assert(!open_codec() && strstr(err, "unexpected"));
    component = "c2.qti.avc.decoder.secure";
    assert(!open_codec() && strstr(err, "unexpected"));
    component = "c2.qti.avc.decoder";
    assert(!stratos_codec_create(16, 8, csd, 5, err, sizeof(err)) && err[0]);
    StratosCodec *s = open_codec();
    assert(s && !err[0]);
    assert(!strcmp(stratos_codec_name(s), component));
    assert(stratos_codec_push(s, au, sizeof(au), 50000, 0) == STRATOS_AGAIN);
    inputs_ready = 1;
    assert(stratos_codec_push(s, au, sizeof(au), 50000, 0) == STRATOS_AGAIN);
    assert(count_config == 1 && !count_input);
    inputs_ready = 1;
    assert(stratos_codec_push(s, au, sizeof(au), 50000, 1) == STRATOS_OK);
    assert(input_pts == 50000 && count_input == 1 && count_config == 1);
    layout = (AMediaFormat){.w = 24,
                            .h = 12,
                            .pitch = 32,
                            .slice = 16,
                            .color = 21,
                            .l = 4,
                            .t = 2,
                            .r = 19,
                            .b = 9,
                            .rect = true,
                            .range = 1,
                            .standard = 1,
                            .transfer = 3};
    output = (AMediaCodecBufferInfo){.size = sizeof(pixels), .presentationTimeUs = 1234567890123LL};
    StratosFrame f;
    outputs_ready = -2;
    assert(stratos_codec_pull(s, &f, 0) == STRATOS_AGAIN);
    outputs_ready = 1;
    assert(stratos_codec_pull(s, &f, 0) == STRATOS_OK);
    assert(f.format == STRATOS_NV12 && f.pts_us == 1234567890123LL && f.width == 16 && f.height == 8);
    assert(f.color_range == 1 && f.color_standard == 1 && f.color_transfer == 3);
    assert(f.data[0] == pixels + 68 && f.data[1] == pixels + 512 + 36 && !f.data[2] &&
           f.stride[1] == 32);
    assert(!count_release);
    assert(stratos_codec_flush(s) == STRATOS_OK && count_release == 1);
    inputs_ready = 3;
    assert(stratos_codec_push(s, au, sizeof(au), 1234, 10) == STRATOS_OK && count_config == 2 &&
           count_input == 2);
    assert(stratos_codec_drain(s, 10) == STRATOS_OK);
    assert(stratos_codec_drain(s, 10) == STRATOS_OK && count_drain == 1);
    layout.color = 19;
    outputs_ready = 1;
    output.flags = 4;
    assert(stratos_codec_pull(s, &f, 20) == STRATOS_OK);
    assert(f.format == STRATOS_I420 && f.data[1] == pixels + 512 + 18 &&
           f.data[2] == pixels + 512 + 128 + 18 && f.stride[2] == 16);
    assert(stratos_codec_pull(s, &f, 0) == STRATOS_EOS && count_release == 2);
    assert(stratos_codec_flush(s) == STRATOS_OK);
    outputs_ready = 1;
    output.size = 0;
    assert(stratos_codec_pull(s, &f, 0) == STRATOS_EOS && count_release == 3);
    stratos_codec_destroy(s);
    /* Buffer-level format may switch. No stale crop or presentation time may carry over. */
    s = open_codec();
    layout.rect = false;
    layout.crop_fields = 15;
    layout.color = 21;
    layout.range = 2;
    outputs_ready = 2;
    output = (AMediaCodecBufferInfo){.size = sizeof(pixels), .presentationTimeUs = 1234};
    assert(stratos_codec_pull(s, &f, 0) == STRATOS_OK && f.color_range == 2);
    assert(f.data[0] == pixels + 68 && f.width == 16 && f.height == 8 && f.pts_us == 1234);
    layout.crop_fields = 0;
    layout.w = 32;
    layout.h = 16;
    layout.pitch = 0;
    layout.slice = 0;
    output.presentationTimeUs = 7654321;
    assert(stratos_codec_pull(s, &f, 0) == STRATOS_OK && f.pts_us == 7654321);
    assert(f.data[0] == pixels && f.data[1] == pixels + 512 && f.crop_right == 31 &&
           f.crop_bottom == 15);
    stratos_codec_destroy(s);
    layout = (AMediaFormat){.w = 24,
                            .h = 12,
                            .pitch = 32,
                            .slice = 16,
                            .color = 19,
                            .l = 4,
                            .t = 2,
                            .r = 19,
                            .b = 9,
                            .rect = true};
    AMediaFormat valid = layout;
    for (int i = 0; i < 13; i++) {
        s = open_codec();
        assert(s);
        outputs_ready = 1;
        layout = valid;
        output = (AMediaCodecBufferInfo){.size = sizeof(pixels)};
        switch (i) {
        case 0:
            layout.l = 1;
            break;
        case 1:
            layout.r = 24;
            break;
        case 2:
            layout.color = 0x7f420888;
            break;
        case 3:
            layout.slice = INT_MAX;
            break;
        case 4:
            layout.pitch = INT_MIN;
            break;
        case 5:
            layout.pitch = 20;
            break;
        case 6:
            layout.slice = 0;
            break;
        case 7:
            output.offset = 1;
            break;
        case 8:
            output.size++;
            break;
        case 9:
            output.size--;
            break;
        case 10:
            layout.t = 3;
            break;
        case 11:
            layout.r = 2;
            break;
        case 12:
            layout.rect = false;
            layout.crop_fields = 3;
            break;
        }
        assert(stratos_codec_pull(s, &f, 0) == STRATOS_ERROR && !f.data[0] && stratos_codec_error(s)[0]);
        stratos_codec_destroy(s);
    }
    /* A raw length-prefixed packet is not an Annex B AU. */
    s = open_codec();
    uint8_t invalid[] = {0, 0, 0, 2, 0x65, 1};
    assert(stratos_codec_push(s, invalid, sizeof(invalid), 0, 0) == STRATOS_ERROR);
    stratos_codec_destroy(s);
    /* An oversized input is never truncated or queued. */
    s = stratos_codec_create(16, 8, NULL, 0, err, sizeof(err));
    uint8_t oversized[sizeof(input) + 1] = {0, 0, 0, 1, 0x65};
    inputs_ready = 1;
    assert(stratos_codec_push(s, oversized, sizeof(oversized), 0, 0) == STRATOS_ERROR);
    assert(count_input == 2 && strstr(stratos_codec_error(s), "capacity"));
    stratos_codec_destroy(s);
    puts("PASS: exact vendor allowlist, CSD retries/flush, PTS, NV12/I420 crop bounds, "
         "EOS, ownership, 20 bad layouts");
}
