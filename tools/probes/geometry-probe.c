/* Fixed integer triangle rasterization workload for emulator comparisons. */
#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif

#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <time.h>
#endif

#define NOINLINE __attribute__((noinline))

enum {
    grid = 48,
    triangles = 48,
    default_batches = 5,
    default_passes = 8,
    max_batches = 8,
    max_passes = 16,
};

struct point { int32_t x, y; };
struct triangle { struct point vertices[3]; };

struct edge {
    int32_t origin;
    int32_t step_x;
    int32_t step_y;
};

struct coverage {
    uint64_t covered;
    uint64_t position_sum;
};

struct sample {
    uint64_t ticks;
    struct coverage result;
};

/* Every pass loads the pixel-center offset, so an optimizing compiler cannot
 * hoist the invariant scene call out of the timed loop. */
static volatile int32_t pixel_center = 1;

static int32_t next_coordinate(uint32_t *state)
{
    *state = *state * UINT32_C(1664525) + UINT32_C(1013904223);
    return (int32_t)((*state >> 16) % (2 * grid + 16)) - 8;
}

static void generate_scene(struct triangle scene[triangles])
{
    uint32_t state = UINT32_C(0x412fb813);
    for (unsigned i = 0; i < triangles; ++i)
        for (unsigned j = 0; j < 3; ++j) {
            scene[i].vertices[j].x = next_coordinate(&state);
            scene[i].vertices[j].y = next_coordinate(&state);
        }
}

static int32_t side(struct point a, struct point b, struct point p)
{
    return (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x);
}

static struct edge make_edge(struct point a, struct point b, int32_t pixel_offset)
{
    struct point first_center = {pixel_offset, pixel_offset};
    return (struct edge){side(a, b, first_center), -2 * (b.y - a.y), 2 * (b.x - a.x)};
}

static NOINLINE struct coverage raster_triangle(const struct triangle *triangle, int32_t pixel_offset,
                                                unsigned triangle_index)
{
    struct point a = triangle->vertices[0];
    struct point b = triangle->vertices[1];
    struct point c = triangle->vertices[2];
    struct coverage result = {0, 0};
    int32_t winding = side(a, b, c);
    if (!winding)
        return result;
    if (winding < 0) {
        struct point before = b;
        b = c;
        c = before;
    }
    struct edge ab = make_edge(a, b, pixel_offset);
    struct edge bc = make_edge(b, c, pixel_offset);
    struct edge ca = make_edge(c, a, pixel_offset);
    for (unsigned y = 0; y < grid; ++y) {
        int32_t ab_at_pixel = ab.origin;
        int32_t bc_at_pixel = bc.origin;
        int32_t ca_at_pixel = ca.origin;
        for (unsigned x = 0; x < grid; ++x) {
            if (ab_at_pixel >= 0 && bc_at_pixel >= 0 && ca_at_pixel >= 0) {
                ++result.covered;
                result.position_sum += (x + 1) * (y + 1) + 3 * (triangle_index + 1);
            }
            ab_at_pixel += ab.step_x;
            bc_at_pixel += bc.step_x;
            ca_at_pixel += ca.step_x;
        }
        ab.origin += ab.step_y;
        bc.origin += bc.step_y;
        ca.origin += ca.step_y;
    }
    return result;
}

static NOINLINE struct coverage raster_scene(const struct triangle scene[triangles], int32_t pixel_offset)
{
    struct coverage result = {0, 0};
    for (unsigned i = 0; i < triangles; ++i) {
        struct coverage item = raster_triangle(&scene[i], pixel_offset, i);
        result.covered += item.covered;
        result.position_sum += item.position_sum;
    }
    return result;
}

static void fail(const char *message)
{
    fprintf(stderr, "geometry-probe: %s\n", message);
    exit(2);
}

static uint64_t timer_frequency(void)
{
#ifdef _WIN32
    LARGE_INTEGER frequency;
    if (!QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0)
        fail("QueryPerformanceFrequency failed");
    return (uint64_t)frequency.QuadPart;
#else
    return UINT64_C(1000000000);
#endif
}

static uint64_t timer_ticks(void)
{
#ifdef _WIN32
    LARGE_INTEGER ticks;
    if (!QueryPerformanceCounter(&ticks) || ticks.QuadPart < 0)
        fail("QueryPerformanceCounter failed");
    return (uint64_t)ticks.QuadPart;
#else
    struct timespec ticks;
    if (clock_gettime(CLOCK_MONOTONIC, &ticks))
        fail("clock_gettime failed");
    return (uint64_t)ticks.tv_sec * UINT64_C(1000000000) + (uint64_t)ticks.tv_nsec;
#endif
}

static struct sample timed_passes(const struct triangle scene[triangles], unsigned passes)
{
    struct coverage result = {0, 0};
    uint64_t begin = timer_ticks();
    for (unsigned pass = 0; pass < passes; ++pass) {
        struct coverage item = raster_scene(scene, pixel_center);
        result.covered += item.covered;
        result.position_sum += item.position_sum;
    }
    uint64_t end = timer_ticks();
    if (end < begin)
        fail("timer went backwards");
    return (struct sample){end - begin, result};
}

static unsigned option_count(const char *value, unsigned limit)
{
    if (!value[0] || strspn(value, "0123456789") != strlen(value))
        fail("batch and pass counts must be decimal integers");
    unsigned long parsed = strtoul(value, NULL, 10);
    if (!parsed || parsed > limit)
        fail("batch or pass count out of range");
    return (unsigned)parsed;
}

static void check_reference(struct coverage result, unsigned passes)
{
    /* Independent point-by-point reference in tests/test-geometry-probe.py. */
    if (result.covered != UINT64_C(12927) * passes || result.position_sum != UINT64_C(8092872) * passes)
        fail("coverage differs from the reference");
}

static void report_sample(const char *phase, unsigned batch, unsigned passes, uint64_t frequency,
                          struct sample sample)
{
    printf("%s,%u,%u,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 "\n",
           phase, batch, passes, sample.ticks, frequency, sample.result.covered, sample.result.position_sum);
}

int main(int argc, char **argv)
{
    unsigned batches = default_batches;
    unsigned passes = default_passes;
    for (int i = 1; i < argc; i += 2) {
        if (i + 1 == argc)
            fail("usage: geometry-probe [--batches 1..8] [--passes 1..16]");
        if (!strcmp(argv[i], "--batches"))
            batches = option_count(argv[i + 1], max_batches);
        else if (!strcmp(argv[i], "--passes"))
            passes = option_count(argv[i + 1], max_passes);
        else
            fail("usage: geometry-probe [--batches 1..8] [--passes 1..16]");
    }

    struct triangle scene[triangles];
    struct sample hot[max_batches];
    generate_scene(scene);
    uint64_t frequency = timer_frequency();
    struct sample first = timed_passes(scene, 1);
    for (unsigned batch = 0; batch < batches; ++batch)
        hot[batch] = timed_passes(scene, passes);

    check_reference(first.result, 1);
    for (unsigned batch = 0; batch < batches; ++batch)
        check_reference(hot[batch].result, passes);

    puts("phase,batch,passes,ticks,ticks_per_second,covered,position_sum");
    report_sample("first-call", 0, 1, frequency, first);
    for (unsigned batch = 0; batch < batches; ++batch)
        report_sample("hot", batch + 1, passes, frequency, hot[batch]);
    return 0;
}
