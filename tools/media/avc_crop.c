/* Qualcomm's byte-buffer output may discard the wrong edges for nonzero
 * AVC crop origins. Request the full image and adjust only the CPU view.
 * GStreamer parses headers and writes SPS syntax. It never decodes pixels. */
#include "avc_crop.h"

#define GST_USE_UNSTABLE_API
#include <gst/codecparsers/gsth264bitwriter.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

enum { HEADER_LIMIT = 4096, AU_LIMIT = 16 * 1024 * 1024, MAX_DIM = 16384 };
struct AvcCrop {
    GstH264NalParser *parser;
    int width, height, left, top, decode_w, decode_h;
    uint8_t sps[HEADER_LIMIT], pps[HEADER_LIMIT], replacement[HEADER_LIMIT];
    size_t sps_size, pps_size, replacement_size;
    uint8_t *scratch;
    size_t capacity;
};

void avc_crop_destroy(AvcCrop *c)
{
    if (!c) return;
    if (c->parser) gst_h264_nal_parser_free(c->parser);
    free(c->scratch);
    free(c);
}

static bool write_sps(const GstH264SPS *sps, uint8_t header, uint8_t *out, size_t *size)
{
    /* Some GstBitWriter versions OR bits into caller-provided storage.
     * Reusing the previous SPS bits would silently corrupt the new VUI. */
    uint8_t raw[HEADER_LIMIT] = {0}, nal[HEADER_LIMIT + 4] = {0};
    guint len = sizeof(raw), n = sizeof(nal);
    if (gst_h264_bit_writer_sps(sps, FALSE, raw, &len) != GST_H264_BIT_WRITER_OK ||
        !len || len > sizeof(raw)) return false;
    /* The writer selects its own nal_ref_idc. Preserve the original byte. */
    raw[0] = header;
    if (gst_h264_bit_writer_convert_to_nal(4, FALSE, FALSE, FALSE, raw, len * 8u,
            nal, &n) != GST_H264_BIT_WRITER_OK || n <= 4 || n > sizeof(nal)) return false;
    *size = n - 4;
    memcpy(out, nal + 4, *size);
    return true;
}

/* Parse the actual rewritten bytes without updating the stream parser's
 * active configuration. Restoring just the crop must recover every input
 * byte, including VUI, trailing bits and emulation-prevention bytes. */
static bool reversible(AvcCrop *c, const GstH264SPS *original)
{
    uint8_t annex[HEADER_LIMIT + 4] = {0, 0, 0, 1};
    memcpy(annex + 4, c->replacement, c->replacement_size);
    GstH264NalUnit unit = {0};
    if (gst_h264_parser_identify_nalu(c->parser, annex, 0, c->replacement_size + 4, &unit) !=
        GST_H264_PARSER_NO_NAL_END || unit.size != c->replacement_size) return false;
    GstH264SPS parsed = {0};
    bool valid = gst_h264_parse_sps(&unit, &parsed) == GST_H264_PARSER_OK &&
        !parsed.frame_cropping_flag && parsed.width == original->width && parsed.height == original->height;
    if (valid) {
        parsed.frame_cropping_flag = 1;
        parsed.frame_crop_left_offset = original->frame_crop_left_offset;
        parsed.frame_crop_right_offset = original->frame_crop_right_offset;
        parsed.frame_crop_top_offset = original->frame_crop_top_offset;
        parsed.frame_crop_bottom_offset = original->frame_crop_bottom_offset;
        size_t n;
        valid = write_sps(&parsed, c->sps[0], annex, &n) && n == c->sps_size && !memcmp(annex, c->sps, n);
    }
    gst_h264_sps_clear(&parsed);
    return valid;
}

static const char *configure(AvcCrop *c, const GstH264SPS *s)
{
    if ((s->profile_idc != 66 && s->profile_idc != 77 && s->profile_idc != 100) ||
        !s->frame_mbs_only_flag || s->chroma_format_idc != 1 || s->separate_colour_plane_flag ||
        s->bit_depth_luma_minus8 || s->bit_depth_chroma_minus8 || s->extension_type)
        return "AVC crop requires progressive 8-bit 4:2:0 Baseline, Main or High";
    if (s->pic_width_in_mbs_minus1 >= MAX_DIM / 16 ||
        s->pic_height_in_map_units_minus1 >= MAX_DIM / 16 ||
        s->frame_crop_left_offset >= MAX_DIM / 2 || s->frame_crop_top_offset >= MAX_DIM / 2 ||
        s->frame_crop_right_offset >= MAX_DIM / 2 || s->frame_crop_bottom_offset >= MAX_DIM / 2)
        return "AVC SPS geometry out of bounds";
    /* Progressive 4:2:0 has 2x2 crop units. Bound before signed arithmetic. */
    int w = 16 * (1 + (int)s->pic_width_in_mbs_minus1);
    int h = 16 * (1 + (int)s->pic_height_in_map_units_minus1);
    c->left = 2 * (int)s->frame_crop_left_offset;
    c->top = 2 * (int)s->frame_crop_top_offset;
    if (s->width != w || s->height != h ||
        w - c->left - 2 * (int)s->frame_crop_right_offset != c->width ||
        h - c->top - 2 * (int)s->frame_crop_bottom_offset != c->height)
        return "AVC SPS and visible dimensions disagree";

    if (!write_sps(s, c->sps[0], c->replacement, &c->replacement_size) ||
        c->replacement_size != c->sps_size || memcmp(c->replacement, c->sps, c->sps_size))
        return "AVC SPS failed lossless round trip";
    c->replacement_size = 0;
    c->decode_w = c->width;
    c->decode_h = c->height;
    if (!c->left && !c->top) return NULL;

    GstH264SPS full = *s;
    full.frame_cropping_flag = 0;
    if (!write_sps(&full, c->sps[0], c->replacement, &c->replacement_size) || !reversible(c, s))
        return "Cannot verify uncropped AVC SPS";
    c->decode_w = w;
    c->decode_h = h;
    return NULL;
}

static const char *inspect(AvcCrop *c, bool config, const uint8_t **data, size_t *size)
{
    const uint8_t *p = *data;
    size_t n = *size, pos = 0, replace_at = 0;
    bool sps = false, pps = false, picture = false;
    if (!p || n < 5 || n > (config ? 2 * HEADER_LIMIT + 8 : AU_LIMIT))
        return "Missing or oversized AVC input";
    while (pos < n) {
        GstH264NalUnit unit = {0};
        GstH264ParserResult status = gst_h264_parser_identify_nalu(c->parser, p, (guint)pos, n, &unit);
        if ((status != GST_H264_PARSER_OK && status != GST_H264_PARSER_NO_NAL_END) ||
            unit.sc_offset < pos || unit.offset < unit.sc_offset + 3 ||
            unit.offset > n || unit.size < 2 || unit.size > n - unit.offset ||
            (p[unit.offset] & 0x80))
            return "Invalid AVC Annex B NAL";
        for (; pos < unit.sc_offset; ++pos) if (p[pos]) return "Garbage between AVC NALs";
        const uint8_t *nal = p + unit.offset;
        pos = (size_t)unit.offset + unit.size;
        if (unit.type == GST_H264_NAL_SPS || unit.type == GST_H264_NAL_PPS) {
            bool sequence = unit.type == GST_H264_NAL_SPS;
            bool *seen = sequence ? &sps : &pps;
            if (*seen || picture || !unit.ref_idc || unit.size > HEADER_LIMIT ||
                (sequence && pps) || (config && !sequence && !sps))
                return "Duplicate, misplaced or invalid AVC parameter set";
            *seen = true;
            uint8_t *saved = sequence ? c->sps : c->pps;
            size_t *length = sequence ? &c->sps_size : &c->pps_size;
            if (config) {
                memcpy(saved, nal, unit.size);
                *length = unit.size;
                if (sequence) {
                    GstH264SPS info = {0};
                    const char *error = gst_h264_parser_parse_sps(c->parser, &unit, &info) ==
                        GST_H264_PARSER_OK ? configure(c, &info) : "Invalid AVC SPS";
                    gst_h264_sps_clear(&info);
                    if (error) return error;
                } else {
                    GstH264PPS info = {0};
                    bool valid = gst_h264_parser_parse_pps(c->parser, &unit, &info) ==
                        GST_H264_PARSER_OK && info.sequence && !info.num_slice_groups_minus1;
                    gst_h264_pps_clear(&info);
                    if (!valid) return "Invalid or unsupported AVC PPS";
                }
            } else if (*length != unit.size || memcmp(saved, nal, *length)) {
                return "AVC parameter set changed; recreate decoder";
            }
            if (sequence) replace_at = unit.offset;
        } else if (config) {
            return "AVC configuration must contain only SPS and PPS";
        } else if (unit.type == GST_H264_NAL_SLICE || unit.type == GST_H264_NAL_SLICE_IDR) {
            GstH264SliceHdr slice = {0};
            if (gst_h264_parser_parse_slice_hdr(c->parser, &unit, &slice, FALSE, FALSE) !=
                GST_H264_PARSER_OK || !slice.pps || !slice.pps->sequence ||
                (!slice.first_mb_in_slice) == picture)
                return "Invalid AVC slice header or picture boundary";
            picture = true;
        } else if (unit.type != GST_H264_NAL_SEI && unit.type != GST_H264_NAL_AU_DELIMITER &&
                   unit.type != GST_H264_NAL_FILLER_DATA) {
            return "Unsupported AVC NAL type";
        }
    }
    if (config ? (!sps || !pps) : !picture) return "Incomplete AVC config or picture";
    if (!replace_at || !c->replacement_size) return NULL;
    /* No writes until the complete input has passed validation. */
    size_t len = n - c->sps_size + c->replacement_size;
    if (len > c->capacity) {
        uint8_t *tmp = realloc(c->scratch, len);
        if (!tmp) return "AVC crop scratch allocation failed";
        c->scratch = tmp;
        c->capacity = len;
    }
    memcpy(c->scratch, p, replace_at);
    memcpy(c->scratch + replace_at, c->replacement, c->replacement_size);
    size_t after = replace_at + c->sps_size;
    memcpy(c->scratch + replace_at + c->replacement_size, p + after, n - after);
    *data = c->scratch;
    *size = len;
    return NULL;
}

const char *avc_crop_create(AvcCrop **out, int *width, int *height,
                            const uint8_t **csd, size_t *size)
{
    if (!out) return "Missing AVC adapter output";
    *out = NULL;
    if (!width || !height || !csd || !size || *width < 1 || *height < 1 ||
        *width > MAX_DIM || *height > MAX_DIM) return "Invalid AVC adapter configuration";
    AvcCrop *c = calloc(1, sizeof(*c));
    if (!c) return "AVC adapter allocation failed";
    c->width = *width;
    c->height = *height;
    c->parser = gst_h264_nal_parser_new();
    const char *error = c->parser ? inspect(c, true, csd, size) : "AVC parser unavailable";
    if (error) {
        avc_crop_destroy(c);
        return error;
    }
    *width = c->decode_w;
    *height = c->decode_h;
    *out = c;
    return NULL;
}

const char *avc_crop_prepare(AvcCrop *c, const uint8_t **data, size_t *size)
{
    if (!c || !data || !size) return "Invalid AVC adapter request";
    return inspect(c, false, data, size);
}

const char *avc_crop_view(const AvcCrop *c, StratosFrame *f)
{
    if (!c || !f || f->width != c->decode_w || f->height != c->decode_h ||
        f->crop_left || f->crop_top || f->crop_right != f->width - 1 ||
        f->crop_bottom != f->height - 1 || f->source_crop_left || f->source_crop_top ||
        f->source_crop_right != f->crop_right || f->source_crop_bottom != f->crop_bottom ||
        f->coded_width < f->width || f->coded_height < f->height ||
        f->slice_height < f->coded_height || f->slice_height > MAX_DIM)
        return "AVC decoder returned unexpected crop or dimensions";
    bool nv12 = f->format == STRATOS_NV12;
    if ((!nv12 && f->format != STRATOS_I420) || !f->data[0] || !f->data[1] ||
        f->stride[0] < f->coded_width || f->stride[0] > MAX_DIM || (f->stride[0] & 1) ||
        f->stride[1] != f->stride[0] / (nv12 ? 1 : 2) ||
        (!nv12 && (!f->data[2] || f->stride[2] != f->stride[1])))
        return "AVC decoder returned unexpected plane layout";
    if (!c->replacement_size) return NULL;
    f->data[0] += (size_t)c->top * (size_t)f->stride[0] + (size_t)c->left;
    for (int i = 1; i <= (nv12 ? 1 : 2); ++i)
        f->data[i] += (size_t)(c->top / 2) * (size_t)f->stride[i] + (size_t)c->left / (nv12 ? 1u : 2u);
    f->crop_left = c->left;
    f->crop_top = c->top;
    f->width = c->width;
    f->height = c->height;
    f->crop_right = c->left + c->width - 1;
    f->crop_bottom = c->top + c->height - 1;
    return NULL;
}
