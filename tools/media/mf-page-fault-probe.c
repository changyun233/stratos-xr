/* Linux-only: compare host memory lifetimes for identical synthetic 4K copies. */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

enum backing { REUSE, HEAP, ANONYMOUS, ANONYMOUS_4K };
enum { WIDTH = 3840, HEIGHT = 2160, NSEC = 1000000000 };

static void *acquire(enum backing mode, size_t bytes)
{
    if (mode == ANONYMOUS || mode == ANONYMOUS_4K) {
        void *buffer = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (buffer == MAP_FAILED)
            return NULL;
        if (mode == ANONYMOUS_4K && madvise(buffer, bytes, MADV_NOHUGEPAGE)) {
            munmap(buffer, bytes);
            return NULL;
        }
        return buffer;
    }
    return malloc(bytes);
}

static int release(enum backing mode, void *buffer, size_t bytes)
{
    if (mode == ANONYMOUS || mode == ANONYMOUS_4K)
        return munmap(buffer, bytes);
    free(buffer);
    return 0;
}

/* Call the real copy even though the test reads back only an observable byte. */
static void *(*volatile copy_frame)(void *, const void *, size_t) = memcpy;

static int fill_frame(enum backing mode, unsigned char *kept, unsigned char *source,
                      size_t bytes, size_t offset, unsigned *digest)
{
    unsigned char *destination = kept ? kept : acquire(mode, bytes);
    if (destination == NULL)
        return -1;
    source[offset] = (unsigned char)(source[offset] + 1);
    copy_frame(destination, source, bytes);
    *digest += destination[offset];
    return kept ? 0 : release(mode, destination, bytes);
}

static int pace(struct timespec start, int frame, int fps)
{
    int64_t elapsed = (int64_t)frame * NSEC / fps;
    start.tv_sec += elapsed / NSEC;
    start.tv_nsec += elapsed % NSEC;
    if (start.tv_nsec >= NSEC) {
        start.tv_sec++;
        start.tv_nsec -= NSEC;
    }
    int status;
    do {
        status = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &start, NULL);
    } while (status == EINTR);
    return status;
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "Usage: %s bgra24|nv12-60 reuse|heap|anon|anon4k\n", argv[0]);
        return 2;
    }
    size_t bytes;
    int fps;
    if (strcmp(argv[1], "bgra24") == 0) {
        bytes = WIDTH * HEIGHT * 4;
        fps = 24;
    } else if (strcmp(argv[1], "nv12-60") == 0) {
        bytes = WIDTH * HEIGHT * 3 / 2;
        fps = 60;
    } else {
        return 2;
    }

    enum backing mode;
    if (strcmp(argv[2], "reuse") == 0)
        mode = REUSE;
    else if (strcmp(argv[2], "heap") == 0)
        mode = HEAP;
    else if (strcmp(argv[2], "anon") == 0)
        mode = ANONYMOUS;
    else if (strcmp(argv[2], "anon4k") == 0)
        mode = ANONYMOUS_4K;
    else
        return 2;

    long page_size = sysconf(_SC_PAGESIZE);
    if (page_size <= 0 || (mode == ANONYMOUS_4K && page_size != 4096))
        return 1;
    unsigned char *source = malloc(bytes);
    unsigned char *kept = mode == REUSE ? acquire(mode, bytes) : NULL;
    if (!source || (mode == REUSE && !kept))
        return 1;
    memset(source, 0x51, bytes);
    unsigned digest = 0;
    for (int frame = 0; frame < 3; frame++)
        if (fill_frame(mode, kept, source, bytes, (size_t)frame, &digest))
            return 1;

    struct timespec start, finish;
    struct rusage before, after;
    if (getrusage(RUSAGE_SELF, &before) || clock_gettime(CLOCK_MONOTONIC, &start))
        return 1;
    for (int frame = 1; frame <= fps; frame++)
        if (fill_frame(mode, kept, source, bytes, (size_t)frame * 4099, &digest)
                || pace(start, frame, fps))
            return 1;
    if (clock_gettime(CLOCK_MONOTONIC, &finish) || getrusage(RUSAGE_SELF, &after))
        return 1;

    int64_t ns = (int64_t)(finish.tv_sec - start.tv_sec) * NSEC + finish.tv_nsec - start.tv_nsec;
    if (ns <= 0)
        return 1;
    printf("format=%s mode=%s frames=%d bytes_per_frame=%zu page_bytes=%ld wall_ns=%" PRId64
           " minor=%ld major=%ld checksum=%u\n", argv[1], argv[2], fps, bytes,
           page_size, ns, after.ru_minflt - before.ru_minflt, after.ru_majflt - before.ru_majflt, digest);
    free(kept);
    free(source);
    return 0;
}
