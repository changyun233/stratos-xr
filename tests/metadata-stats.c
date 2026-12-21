// Public POSIX fixture. Compare the same calls with and without the preloaded observer.
#define _GNU_SOURCE
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <sys/wait.h>
#include <unistd.h>
#include "../tools/probes/metadata-layout.h"

#define TRY(expr) do { errno = EDOM; int ret = (expr); printf("%d %d\n", ret, errno); } while (0)

int main(void)
{
    struct metadata_file *page = mmap(NULL, sizeof(*page), PROT_READ | PROT_WRITE, MAP_SHARED, 9, 0);
    assert(page != MAP_FAILED);
    int dir = open(".", O_RDONLY | O_DIRECTORY);
    int file = open("present", O_CREAT | O_RDWR, 0600);
    assert(dir >= 0 && file >= 0);
    struct stat s;
    struct statfs fs;
    for (unsigned i = 1; i <= 3; ++i) {
        __atomic_store_n(&page->phase, i, __ATOMIC_RELEASE);
        TRY(stat("present", &s));
        assert(S_ISREG(s.st_mode));
        TRY(stat("missing", &s));
        TRY(lstat("present", &s));
        TRY(fstat(file, &s));
        TRY(fstatat(dir, "present", &s, AT_SYMLINK_NOFOLLOW));
        TRY(fstatat(dir, "missing", &s, 0));
        TRY(fstatfs(file, &fs));
        TRY(access("missing", F_OK));
        DIR *d = opendir("directory");
        assert(d);
        errno = ERANGE;
        unsigned total = 0;
        while (readdir(d)) ++total;
        printf("%u %d\n", total, errno);
        assert(total == 2);
        TRY(closedir(d));
        int copy = dup(dir);
        DIR *dup_dir = fdopendir(copy);
        assert(dup_dir);
        TRY(closedir(dup_dir));
        for (unsigned n = 0; n < 128; ++n) TRY(access("present", F_OK));
        pid_t child = fork();
        assert(child >= 0);
        if (!child) {
            (void)access("missing", F_OK);
            _exit(0);
        }
        int status;
        assert(waitpid(child, &status, 0) == child && status == 0);
        __atomic_store_n(&page->phase, 0, __ATOMIC_RELEASE);
        (void)access("missing", F_OK);
    }
    return 0;
}
