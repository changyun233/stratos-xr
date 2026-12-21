/* Shared by GLSL and the host arithmetic test. Each chroma pair stores U in
 * bits 0..7, V in bits 16..23. Intermediate lane sums stay below 1024. */
uint lanes(uint pair)
{
    return (pair & 255u) | ((pair & 65280u) << 8);
}

uint midpoint(uint a, uint b)
{
    return ((a + b + 0x00010001u) >> 1) & 0x00ff00ffu;
}

uint vertical(uint near_row, uint far_row)
{
    return ((3u * near_row + far_row + 0x00020002u) >> 2) & 0x00ff00ffu;
}

/* Widen by repeating the centered byte, sign-extend, truncate each product. */
int product16(uint b, int coefficient)
{
    int t = int(b ^ 128u);
    return ((257 * t - (t >= 128 ? 65536 : 0)) * coefficient) >> 16;
}

uint sat8(int x)
{
    return uint(x < 0 ? 0 : (x > 255 ? 255 : x));
}

uint bgra(uint y, uint uv)
{
    int yy = product16(y, 298) + 128;
    uint u = uv & 255u, v = uv >> 16;
    uint b = sat8(yy + product16(u, 541));
    uint g = sat8(yy + product16(u, -55) + product16(v, -136));
    uint r = sat8(yy + product16(v, 459));
    return b | (g << 8) | (r << 16) | 0xff000000u;
}

/* Four adjacent luma samples, two chroma samples and the next pair.
 * Interpolate horizontally on each chroma row before vertical rounding. */
void convert_four(uint word_x, uint row)
{
    const uint stride = 3840u / 4u, rows = 2160u;
    uint near_y = row / 2u;
    uint far_y = near_y;
    if (row > 0u && row + 1u < rows)
        far_y = ((row & 1u) != 0u) ? near_y + 1u : near_y - 1u;
#ifdef STRATOS_GST_8
    /* GStreamer 1.26.1, 2160 lines and exactly 8 workers. The first
     * partition starts at -1. Each later partition starts on an even
     * row, so its two chroma contributors address the same NV12 row. */
    if (row >= 270u)
        far_y = near_y;
#endif
    uint a = (rows + near_y) * stride + word_x;
    uint b = (rows + far_y) * stride + word_x;
    uint av = input_words[a], bv = input_words[b];
    uint a0 = lanes(av), a2 = lanes(av >> 16), b0 = lanes(bv), b2 = lanes(bv >> 16);
    uint a4 = a2, b4 = b2;
    if (word_x + 1u < stride) {
        a4 = lanes(input_words[a + 1u]);
        b4 = lanes(input_words[b + 1u]);
    }
    uint pos = row * stride + word_x, y = input_words[pos];
    output_pixels[4u * pos] = bgra(y & 255u, vertical(a0, b0));
    output_pixels[4u * pos + 1u] = bgra((y >> 8) & 255u, vertical(midpoint(a0, a2), midpoint(b0, b2)));
    output_pixels[4u * pos + 2u] = bgra((y >> 16) & 255u, vertical(a2, b2));
    output_pixels[4u * pos + 3u] = bgra(y >> 24, vertical(midpoint(a2, a4), midpoint(b2, b4)));
}
