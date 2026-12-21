#ifndef STRATOS_COLOR_VULKAN_FIXTURE_H
#define STRATOS_COLOR_VULKAN_FIXTURE_H
#include <stdint.h>
static void fill_frame(uint8_t *data, unsigned frame)
{
    uint32_t state = 12345 + 301 * frame;
    for (int i = 0; i < N * 3 / 2; ++i) {
        state = 1664525u * state + 1013904223u;
        uint8_t byte = (uint8_t)(state >> 24);
        if (frame == 0 && i >= N) byte = ((i - N) / W) % 2 ? 240 : 16;
        if (frame == 1) byte = (uint8_t)(16 + byte % (i < N ? 220 : 225));
        data[i] = byte;
    }
    /* Unique neutral chroma frame tag, also exercising the top row. */
    for (int i = 0; i < 16; ++i) data[i] = frame & (1u << i) ? 235 : 16;
    for (int i = 0; i < 18; ++i) data[N + i] = 128;
}
#endif
