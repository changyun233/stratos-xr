// Self-contained public zlib ABI probe. No game files or application DLLs.
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include "zlib.h"

struct api {
    int (*init)(z_streamp, const char *, int);
    int (*step)(z_streamp, int);
    int (*end)(z_streamp);
    int (*pack)(Bytef *, uLongf *, const Bytef *, uLong, int);
    int (*unpack)(Bytef *, uLongf *, const Bytef *, uLong);
};
static unsigned char input[65536], packed[66000], output[65536];

static int load(const char *path, struct api *api)
{
    HMODULE dll = LoadLibraryA(path);
    if (!dll) {
        fprintf(stderr, "LoadLibrary failed %lu\n", GetLastError());
        return 0;
    }
#define GET(field, name) do { \
    FARPROC p = GetProcAddress(dll, name); \
    if (!p) { fprintf(stderr, "Missing %s\n", name); return 0; } \
    memcpy(&api->field, &p, sizeof(p)); \
} while (0)
    GET(init, "inflateInit_");
    GET(step, "inflate");
    GET(end, "inflateEnd");
    GET(pack, "compress2");
    GET(unpack, "uncompress");
    return 1;
}

static int stream_check(struct api *api, uLong n, uLong size)
{
    z_stream s = {0};
    if (api->init(&s, ZLIB_VERSION, sizeof(s)) != Z_OK) return 0;
    s.next_in = packed;
    s.avail_in = size / 2;
    s.next_out = output;
    s.avail_out = sizeof(output);
    int ok = api->step(&s, Z_NO_FLUSH) == Z_OK && s.avail_in == 0;
    s.avail_in = size - size / 2;
    ok = ok && api->step(&s, Z_FINISH) == Z_STREAM_END && s.total_out == n;
    return api->end(&s) == Z_OK && ok && memcmp(input, output, n) == 0;
}

static double measure(struct api *api, uLong n, uLong size, double hz)
{
    unsigned count = 1048576u / n;
    LARGE_INTEGER begin, end;
    memset(output, 0, n);
    if (!QueryPerformanceCounter(&begin)) return -1;
    for (unsigned i = 0; i < count; i++) {
        uLongf len = n;
        if (api->unpack(output, &len, packed, size) != Z_OK || len != n) return -1;
    }
    if (!QueryPerformanceCounter(&end) || memcmp(output, input, n)) return -1;
    return (end.QuadPart - begin.QuadPart) * 1e9 / (hz * count);
}

int main(int argc, char **argv)
{
    if (argc < 2 || argc > 4) return 2;
    struct api api[2];
    if (!load(argv[1], api) || (argc > 2 && !load(argv[2], api + 1))) return 2;
    if (argc == 2) api[1] = api[0];
    if (api[0].unpack == api[1].unpack && argc > 2) return 2;
    LARGE_INTEGER freq;
    if (!QueryPerformanceFrequency(&freq) || freq.QuadPart <= 0) return 2;
    unsigned trial = argc == 4 ? (unsigned)atoi(argv[3]) : 0;
    unsigned sizes[] = {64, 4096, 65536};
    for (unsigned k = 0; k < 6; ++k) {
        unsigned slot = (k + trial) % 6, noise = slot % 2, n = sizes[slot / 2];
        uint32_t state = 31991;
        static const char pattern[] = "assets/world/tiles/item_0123456789.dat\n";
        for (unsigned i = 0; i < n; i++) {
            state = 1664525u * state + 1013904223u;
            input[i] = noise ? state >> 24 : (unsigned char)pattern[i % (sizeof(pattern) - 1)];
        }
        uLongf size = sizeof(packed);
        if (api[0].pack(packed, &size, input, n, 6) != Z_OK) return 1;
        for (unsigned m = 0; m < 2; ++m) {
            memset(output, 0, n);
            if (!stream_check(&api[m], n, size)) return 1;
        }
        if (argc == 2) continue;
        for (unsigned r = 0; r <= 8; ++r) {
            double times[2];
            for (unsigned i = 0; i < 2; ++i) {
                unsigned m = i ^ ((trial + r + k) & 1);
                times[m] = measure(&api[m], n, size, freq.QuadPart);
                if (times[m] <= 0) return 1;
            }
            if (r) printf("bytes=%u packed=%lu noise=%u round=%u x64_ns=%.2f arm64ec_ns=%.2f\n",
                          n, size, noise, r, times[0], times[1]);
        }
    }
    puts("zlib stream checks passed");
    return 0;
}
