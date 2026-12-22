#ifndef STRATOS_DRAW_WORKLOAD_H
#define STRATOS_DRAW_WORKLOAD_H
#include <stdint.h>

enum { WIDTH = 1920, HEIGHT = 1080, DRAW_COUNT = 12 };
struct rect { int x0, y0, x1, y1; };

static inline struct rect draw_rect(int high, int i)
{
    if (!high)
        return (struct rect){i * WIDTH / DRAW_COUNT, 0, (i + 1) * WIDTH / DRAW_COUNT, HEIGHT};
    /* Areas overlap in the middle, but have distinct edges to test draw coverage. */
    return (struct rect){13 * i, 7 * (i % 7), WIDTH - 9 * (i % 5), HEIGHT - 11 * (i % 4)};
}

static inline unsigned colour_mask(unsigned round, int i)
{
    return 1u + ((round + 3u * (unsigned)i) % 7u);
}

static inline uint32_t packed(unsigned mask)
{
    return UINT32_C(0xff000000) | ((mask & 1) ? 255u : 0u) |
           ((mask & 2) ? 0xff00u : 0u) | ((mask & 4) ? 0xff0000u : 0u);
}
#endif
