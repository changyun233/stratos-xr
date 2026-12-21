// Optional Wine PE page sharing for the isolated window test. Never launches a client.
// Android Bionic arm64 and Linux x86_64 (host tests) use a single off_t syscall argument.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

_Static_assert(sizeof(off_t) == 8 && sizeof(void *) == 8, "64-bit systems only");
enum { PAGE_BYTES = 4096 };

static int ends_with(const char *s, const char *suffix)
{
    size_t len = strlen(s), tail = strlen(suffix);
    return len >= tail && !strcmp(s + len - tail, suffix);
}

// Concurrent launches may prepare the same pages. Publish only complete, read-only
// files. Never truncate an inode that another process might already have mapped.
static int publish(const char *path, const char *src, size_t n)
{
    char tmp[PATH_MAX];
    int len = snprintf(tmp, sizeof(tmp), "%s.XXXXXX", path);
    if (len < 0 || (size_t)len >= sizeof(tmp)) return -1;
    int f = mkostemp(tmp, O_CLOEXEC);
    if (f < 0) return -1;
    while (n) {
        ssize_t wrote = write(f, src, n);
        if (wrote < 0 && errno == EINTR) continue;
        if (wrote <= 0) break;
        n -= wrote;
        src += wrote;
    }
    int complete = !n && !fchmod(f, 0400);
    if (close(f) || !complete || rename(tmp, path)) {
        unlink(tmp);
        return -1;
    }
    return open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
}

// Wine reads a PE section into its own page-aligned RW image reservation when it
// cannot map the source file. Leave the final partial page and its padding alone.
// Each process still receives private, writable pages for its own relocations.
static void share_pages(const char *root, void *dst, size_t count, off_t off, int executable)
{
    size_t n = count & ~(size_t)(PAGE_BYTES - 1);
    char path[PATH_MAX];
    int len = snprintf(path, sizeof(path), "%s/pages-%lx", root, (unsigned long)off);
    if (!n || len < 0 || (size_t)len >= sizeof(path)) return;

    int cache = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (cache < 0 && errno == ENOENT) cache = publish(path, dst, n);
    if (cache < 0) return;
    struct stat st;
    if (!fstat(cache, &st) && S_ISREG(st.st_mode) && st.st_uid == getuid() &&
        !(st.st_mode & 0222) && st.st_size == (off_t)n) {
        // Verify every byte against the current read. Never rely on the name,
        // version or size alone. Also check compatibility with Wine's final RX mode.
        int prot = PROT_READ | (executable ? PROT_EXEC : 0);
        void *view = mmap(NULL, n, prot, MAP_PRIVATE, cache, 0);
        if (view != MAP_FAILED) {
            if (!memcmp(view, dst, n))
                mmap(dst, n, PROT_READ | PROT_WRITE, MAP_FIXED | MAP_PRIVATE, cache, 0);
            munmap(view, n);
        }
    }
    close(cache);
}

static void check_image(int fd, void *dst, size_t count, off_t off, void *caller)
{
    // Only the three measured raw sections in the 64-bit library already present
    // in prefix 4. Unknown sections, other apps and partial reads remain untouched.
    if (!((off == 0x600 && count == 0xb03ca00) ||
          (off == 0xb03d000 && count == 0x18cc800) ||
          (off == 0xc9d1800 && count == 0x62ba00))) return;
    const char *root = getenv("STRATOS_PAGE_DIR");
    if (!root || root[0] != '/' || sysconf(_SC_PAGESIZE) != PAGE_BYTES) return;
    struct stat st;
    if (lstat(root, &st) || !S_ISDIR(st.st_mode) || st.st_uid != getuid() || (st.st_mode & 0077)) return;
    Dl_info info;
    if (!dladdr(caller, &info) || !info.dli_fname || !ends_with(info.dli_fname, "/ntdll.so")) return;
    if (fstat(fd, &st) || st.st_size != 219863192 || !S_ISREG(st.st_mode) || st.st_uid != getuid()) return;
    char link[64], file[PATH_MAX];
    snprintf(link, sizeof(link), "/proc/self/fd/%d", fd);
    ssize_t len = readlink(link, file, sizeof(file) - 1);
    if (len <= 0 || len >= (ssize_t)sizeof(file) - 1) return;
    file[len] = 0;
    if (!ends_with(file, "/xuser-4/.wine/drive_c/StratosUI/bin/cef/cef.win64/libcef.dll")) return;
    share_pages(root, dst, count, off, off == 0x600);
}

ssize_t pread(int fd, void *dst, size_t size, off_t off)
{
    ssize_t r = syscall(SYS_pread64, fd, dst, size, off);
    if (r >= (6 << 20) && r == (ssize_t)size && !((uintptr_t)dst & (PAGE_BYTES - 1))) {
        int saved = errno;
        check_image(fd, dst, size, off, __builtin_return_address(0));
        errno = saved;
    }
    return r;
}
