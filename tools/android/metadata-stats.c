// For the opt-in public PE lookup fixture. Only the arguments of the original
// libc function are forwarded. No paths or directory entries are examined.
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <time.h>
#include <unistd.h>
#include "../probes/metadata-layout.h"

static struct metadata_file *stats;
static pid_t owner;

__attribute__((constructor)) static void metadata_init(void)
{
    const int saved = errno;
    const char *pid = getenv("STRATOS_METADATA_PID");
    const char *probe = getenv("STRATOS_METADATA_PROBE");
    struct stat st;
    char *end;
    if (!pid || !probe || (strcmp(probe, "open-x86_64.exe") && strcmp(probe, "open-arm64ec.exe")))
        goto done;
    if (strtol(pid, &end, 10) != getpid() || *end)
        goto done;
    /* The dedicated launcher created fd 9 with mktemp and mode 0600. */
    if (fstat(9, &st) || !S_ISREG(st.st_mode) || (st.st_mode & 077) ||
        st.st_uid != getuid() || st.st_nlink != 1 || st.st_size != sizeof(*stats))
        goto done;
    void *p = mmap(NULL, sizeof(*stats), PROT_READ | PROT_WRITE, MAP_SHARED, 9, 0);
    if (p == MAP_FAILED)
        goto done;
    struct metadata_file *page = p;
    owner = getpid();
    __atomic_store_n(&stats, page, __ATOMIC_RELEASE);
    __atomic_store_n(&page->magic, STRATOS_STATS_MAGIC, __ATOMIC_RELEASE);
done:
    errno = saved;
}

struct measurement {
    struct metadata_row *row;
    struct timespec start;
    int timed;
};

static struct measurement begin(enum metadata_op op)
{
    struct measurement sample = {0};
    struct metadata_file *page = __atomic_load_n(&stats, __ATOMIC_ACQUIRE);
    if (!page)
        return sample;
    uint32_t phase = __atomic_load_n(&page->phase, __ATOMIC_ACQUIRE);
    if (phase == 0 || phase > 3 || owner != getpid())
        return sample;
    sample.row = &page->rows[phase - 1][op];
    uint64_t seq = __atomic_fetch_add(&sample.row->calls, 1, __ATOMIC_RELAXED);
    if (seq % STRATOS_STATS_SAMPLE_PERIOD == 0)
        sample.timed = clock_gettime(CLOCK_MONOTONIC, &sample.start) == 0;
    return sample;
}

static void finish(struct measurement sample, int negative_or_null)
{
    if (!sample.row)
        return;
    if (sample.timed) {
        struct timespec end;
        if (!clock_gettime(CLOCK_MONOTONIC, &end)) {
            int64_t ns = (end.tv_sec - sample.start.tv_sec) * INT64_C(1000000000)
                       + end.tv_nsec - sample.start.tv_nsec;
            if (ns >= 0) {
                __atomic_fetch_add(&sample.row->total_sample_ns, (uint64_t)ns, __ATOMIC_RELAXED);
                __atomic_fetch_add(&sample.row->timed_calls, 1, __ATOMIC_RELAXED);
            }
        }
    }
    if (negative_or_null)
        __atomic_fetch_add(&sample.row->negative_or_null, 1, __ATOMIC_RELAXED);
}

/* RTLD_NEXT keeps other preloads in the original dispatch path. Resolve lazily
 * so calls made before constructors also work. All ten symbols exist on the
 * supported Bionic API. Preserve even a preexisting errno across successful
 * calls, in particular across EOF from readdir. */
#define OBSERVE(type, name, op, parameters, arguments, empty_result) \
    type name parameters { \
        static __typeof__(&name) next; \
        const int incoming_errno = errno; \
        __typeof__(&name) original = __atomic_load_n(&next, __ATOMIC_ACQUIRE); \
        if (!original) { \
            original = (__typeof__(&name))dlsym(RTLD_NEXT, #name); \
            __atomic_store_n(&next, original, __ATOMIC_RELEASE); \
        } \
        struct measurement sample = begin(op); \
        errno = incoming_errno; \
        type result = original arguments; \
        const int outgoing_errno = errno; \
        finish(sample, (empty_result)); \
        errno = outgoing_errno; \
        return result; \
    }

OBSERVE(int, stat, META_STAT, (const char *p, struct stat *s), (p, s), result < 0)
OBSERVE(int, lstat, META_LSTAT, (const char *p, struct stat *s), (p, s), result < 0)
OBSERVE(int, fstat, META_FSTAT, (int fd, struct stat *s), (fd, s), result < 0)
OBSERVE(int, fstatat, META_FSTATAT, (int fd, const char *p, struct stat *s, int flags), (fd,p,s,flags), result < 0)
OBSERVE(int, fstatfs, META_FSTATFS, (int fd, struct statfs *s), (fd, s), result < 0)
OBSERVE(int, access, META_ACCESS, (const char *p, int mode), (p, mode), result < 0)
OBSERVE(DIR *, opendir, META_OPENDIR, (const char *p), (p), !result)
OBSERVE(DIR *, fdopendir, META_FDOPENDIR, (int fd), (fd), !result)
OBSERVE(struct dirent *, readdir, META_READDIR, (DIR *dir), (dir), !result)
OBSERVE(int, closedir, META_CLOSEDIR, (DIR *dir), (dir), result < 0)

#if defined(__GLIBC__) && defined(__x86_64__)
// Older glibc ABI used by the public Linux Proton container in the host check.
OBSERVE(int, __xstat, META_STAT, (int version, const char *p, struct stat *s), (version,p,s), result < 0)
OBSERVE(int, __lxstat, META_LSTAT, (int version, const char *p, struct stat *s), (version,p,s), result < 0)
OBSERVE(int, __fxstat, META_FSTAT, (int version, int fd, struct stat *s), (version,fd,s), result < 0)
OBSERVE(int, __fxstatat, META_FSTATAT, (int version, int fd, const char *p, struct stat *s, int flags),
        (version,fd,p,s,flags), result < 0)
#endif
