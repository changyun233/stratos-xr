/* Fixed-size progressive BT.709 MPEG-2 NV12 -> BGRA. No codec or plugin API. */
#ifndef STRATOS_COLOR_KERNEL_H
#define STRATOS_COLOR_KERNEL_H
#include <stdint.h>
enum { W = 3840, H = 2160, N = W * H };
_Static_assert(W % 16 == 0 && H % 2 == 0, "No vector tail or partial chroma row");
enum { GROUPS = H / 2 + 1 }; /* one first line, two lines per pair, one last line */
#ifdef __aarch64__
#include <arm_neon.h>
typedef struct {
    uint8x16_t u, v;
} UV;
/* Cosited even pixels. Interpolate odd pixels before vertical upsampling.
 * Clamp the last odd pixel without a vector load across the row boundary. */
static inline UV expand(const uint8_t *p, int last)
{
    uint8x16_t uv = vld1q_u8(p);
    uint8x16_t shifted = vextq_u8(uv, uv, 2);
    uint16_t edge;
    __builtin_memcpy(&edge, p + (last ? 14 : 16), 2);
    shifted = vreinterpretq_u8_u16(vsetq_lane_u16(edge, vreinterpretq_u16_u8(shifted), 7));
    uint8x16_t half = vrhaddq_u8(uv, shifted);
    uint8x16_t ea = vuzp1q_u8(uv, half), eb = vuzp2q_u8(uv, half);
    return (UV){vzip1q_u8(ea, vextq_u8(ea, ea, 8)), vzip1q_u8(eb, vextq_u8(eb, eb, 8))};
}
/* GStreamer 1.26.1 AYUV -> ARGB truncates each signed product separately.
 * A doubling multiply-high is exact only for even coefficients. */
static inline int16x8_t product(int16x8_t v, int k)
{
    if (!(k & 1))
        return vqdmulhq_n_s16(v, k / 2);
    int16x4_t lo = vshrn_n_s32(vmull_n_s16(vget_low_s16(v), k), 16);
    return vshrn_high_n_s32(lo, vmull_high_n_s16(v, k), 16);
}
/* Repeat each centered byte, including the low byte, as in the ORC kernel. */
static inline int16x8_t widen(uint8x8_t b)
{
    uint8x16_t x = vcombine_u8(b, b);
    x = veorq_u8(x, vdupq_n_u8(128));
    return vreinterpretq_s16_u8(vzip1q_u8(x, x));
}
static inline uint8x8x4_t convert8(uint8x8_t yy, uint8x8_t uu, uint8x8_t vv)
{
    int16x8_t y = vaddq_s16(product(widen(yy), 298), vdupq_n_s16(128));
    int16x8_t u = widen(uu), v = widen(vv);
    return (uint8x8x4_t){{vqmovun_s16(vaddq_s16(y, product(u, 541))),
                          vqmovun_s16(vaddq_s16(vaddq_s16(y, product(u, -55)), product(v, -136))),
                          vqmovun_s16(vaddq_s16(y, product(v, 459))), vdup_n_u8(255)}};
}
/* Rounded average of a and floor((a+b)/2) gives floor((3*a+b+2)/4). */
static inline void line(const uint8_t *y, UV a, UV b, uint8_t *dst)
{
    uint8x16_t u = vrhaddq_u8(a.u, vhaddq_u8(a.u, b.u));
    uint8x16_t v = vrhaddq_u8(a.v, vhaddq_u8(a.v, b.v));
    vst4_u8(dst, convert8(vld1_u8(y), vget_low_u8(u), vget_low_u8(v)));
    vst4_u8(dst + 32, convert8(vld1_u8(y + 8), vget_high_u8(u), vget_high_u8(v)));
}
static void kernel(const uint8_t *src, uint8_t *dst, int begin, int end)
{
    for (int j = begin; j < end; j++) {
        int top = j ? 2 * j - 1 : 0, bot = j == H / 2 ? H - 1 : 2 * j;
        const uint8_t *aa = src + N + (top / 2) * W, *bb = src + N + (bot / 2) * W;
        for (int x = 0; x < W; x += 16) {
            UV a = expand(aa + x, x == W - 16), b = expand(bb + x, x == W - 16);
            line(src + top * W + x, a, b, dst + 4 * (top * W + x));
            if (bot != top)
                line(src + bot * W + x, b, a, dst + 4 * (bot * W + x));
        }
    }
}
#endif
#if !defined(__aarch64__) || defined(TEST_NEON)
static int cx(const uint8_t *row, int x, int c)
{
    int a = row[(x & ~1) + c];
    return x % 2 && x + 1 < W ? (a + row[x + 1 + c] + 1) / 2 : a;
}
static int q(int x, int k) { return ((int16_t)((x ^ 128) * 257) * k) >> 16; }
static uint8_t clamp(int x) { return x < 0 ? 0 : x > 255 ? 255 : x; }
static void reference(const uint8_t *src, uint8_t *dst, int begin, int end)
{
    for (int j = begin ? 2 * begin - 1 : 0; j < (end > H / 2 ? H : 2 * end - 1); j++) {
        const uint8_t *a = src + N + (j / 2) * W;
        const uint8_t *b = j == 0 || j == H - 1 ? a : (j % 2 ? a + W : a - W);
        for (int x = 0; x < W; x++) {
            int u = (3 * cx(a, x, 0) + cx(b, x, 0) + 2) / 4, v = (3 * cx(a, x, 1) + cx(b, x, 1) + 2) / 4;
            int i = j * W + x, y = q(src[i], 298) + 128;
            dst[4 * i] = clamp(y + q(u, 541));
            dst[4 * i + 1] = clamp(y + q(u, -55) + q(v, -136));
            dst[4 * i + 2] = clamp(y + q(v, 459));
            dst[4 * i + 3] = 255;
        }
    }
}
#endif
#ifndef __aarch64__
#define kernel reference
#endif
#endif
