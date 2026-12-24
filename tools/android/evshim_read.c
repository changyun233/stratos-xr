// Exercise evshim via LD_PRELOAD without requiring an input device.
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/eventfd.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define CHECK(x) do { if (!(x)) { perror(#x); exit(1); } } while (0)

static uint64_t now(void) {
    struct timespec t;
    CHECK(!clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t));
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

static void bench(const char *label, int fd, int writer, int regular) {
    uint64_t v = 0;
    for (int trial = 0; trial < 10; ++trial) {
        uint64_t start = now();
        for (uint64_t i = 1; i <= 20000; ++i) {
            if (regular) CHECK(lseek(fd, 0, SEEK_SET) == 0);
            if (writer >= 0) CHECK(write(writer, &i, sizeof i) == sizeof i);
            CHECK(read(fd, &v, sizeof v) == sizeof v);
            CHECK(v == (writer >= 0 ? i : 0));
        }
        uint64_t elapsed = now() - start;
        if (trial >= 2) printf("%s %.2f\n", label, elapsed / 20000.0);
    }
}

int main(void) {
    int p[2], s[2], e = eventfd(0, EFD_NONBLOCK), z = open("/dev/zero", O_RDONLY);
    CHECK(e >= 0 && z >= 0 && !pipe(p) && !socketpair(AF_UNIX, SOCK_STREAM, 0, s));
    char file[] = "./read-XXXXXX";
    int f = mkstemp(file);
    CHECK(f >= 0 && !unlink(file));
    uint64_t v = 0;
    CHECK(write(f, &v, sizeof v) == sizeof v);
    CHECK(read(-1, &v, sizeof v) == -1 && errno == EBADF);
    CHECK(read(e, &v, sizeof v) == -1 && errno == EAGAIN);
    CHECK(open("/dev/input/event0", O_RDONLY) == -1 && errno == ENOENT);
    bench("pipe", p[0], p[1], 0);
    bench("eventfd", e, e, 0);
    bench("socket", s[0], s[1], 0);
    bench("file", f, -1, 1);
    CHECK(dup2(z, f) == f);
    bench("zero", f, -1, 0);
    return 0;
}
