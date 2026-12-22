/* Synthetic CPU validation only. Test the scan-line oracle against explicit
 * per-rectangle blending for every hardware pixel including scissor edges. */
#include <assert.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "workload.h"

int main(void)
{
    uint32_t *pixels = malloc((size_t)WIDTH * HEIGHT * sizeof(*pixels));
    if (!pixels) return 1;
    for (int high = 0; high < 2; ++high) {
        uint64_t area = 0;
        for (int i = 0; i < DRAW_COUNT; ++i) {
            struct rect r = draw_rect(high, i);
            assert(0 <= r.x0 && r.x0 < r.x1 && r.x1 <= WIDTH);
            assert(0 <= r.y0 && r.y0 < r.y1 && r.y1 <= HEIGHT);
            area += (uint64_t)(r.x1 - r.x0) * (r.y1 - r.y0);
        }
        assert(high ? (area > UINT64_C(10) * WIDTH * HEIGHT) : area == WIDTH * HEIGHT);
        for (unsigned seed = 0; seed < 7; ++seed) {
            for (int j = 0; j < WIDTH * HEIGHT; ++j)
                pixels[j] = UINT32_C(0xff000000);
            for (int i = 0; i < DRAW_COUNT; ++i) {
                struct rect r = draw_rect(high, i);
                uint32_t src = packed(colour_mask(seed,i)) & UINT32_C(0xffffff);
                for (int y=r.y0; y<r.y1; ++y) {
                    for (int x=r.x0; x<r.x1; ++x) {
                        uint32_t dest = pixels[y*WIDTH+x] & UINT32_C(0xffffff);
                        pixels[y*WIDTH+x] = UINT32_C(0xff000000) | ((src & ~dest) + (dest & ~src));
                    }
                }
            }
            uint64_t digest=UINT64_C(14695981039346656037);
            for (int y=0; y<HEIGHT; ++y) {
                unsigned char edges[WIDTH+1] = {0};
                for (int i=0; i<DRAW_COUNT; ++i) {
                    struct rect r=draw_rect(high,i);
                    if (y>=r.y0 && y<r.y1) {
                        edges[r.x0]^=colour_mask(seed,i);
                        edges[r.x1]^=colour_mask(seed,i);
                    }
                }
                unsigned mask=0;
                for (int x=0; x<WIDTH; ++x) {
                    mask ^= edges[x];
                    uint32_t actual = pixels[y*WIDTH+x];
                    assert(actual == packed(mask));
                    digest=(digest ^ actual)*UINT64_C(1099511628211);
                }
            }
            printf("%s %u %016"PRIx64"\n",high?"high":"low",seed,digest);
        }
        fprintf(stderr,"%s covered=%"PRIu64" overdraw=%.4f\n",high?"high":"low",area,(double)area/(WIDTH*HEIGHT));
    }
    free(pixels);
    return 0;
}
