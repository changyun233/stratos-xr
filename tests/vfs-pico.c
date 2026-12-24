#define _GNU_SOURCE
#include <assert.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

/* Simulate the extra directory scan after a Wine case mismatch. */
static int lookup(int fd, const char *name, struct stat *st, unsigned *scans)
{
    if (fstatat(fd, name, st, 0) == 0) return 0;
    assert(errno == ENOENT);
    (*scans)++;
    DIR *dir = fdopendir(openat(fd, ".", O_RDONLY | O_DIRECTORY));
    assert(dir);
    struct dirent *de;
    int result = -1;
    while ((de = readdir(dir))) {
        if (!strcasecmp(name, de->d_name)) {
            result = fstatat(fd, de->d_name, st, 0);
            break;
        }
    }
    assert(!closedir(dir));
    return result;
}

static double now(void)
{
    struct timespec ts;
    assert(!clock_gettime(CLOCK_MONOTONIC, &ts));
    return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
}

int main(int argc, char **argv)
{
    static char names[1024][256];
    static ino_t expected[1024];
    int n = 0;
    assert(!chdir("MSFS2024/Packages"));
    int fd = open(".", O_DIRECTORY | O_RDONLY);
    assert(fd >= 0);
    while (n < 1024 && fgets(names[n], sizeof(names[n]), stdin)) {
        char *s = names[n];
        assert(strchr(s, '\n') && !strchr(s, '/'));
        s[strcspn(s, "\n")] = 0;
        assert(*s && *s != '.');
        if (argc == 2 && !strcmp(argv[1], "init")) assert(!mkdir(s, 0700));
        struct stat st;
        assert(!fstatat(fd, s, &st, 0));
        expected[n++] = st.st_ino;
    }
    assert(n && feof(stdin));
    if (argc == 2) return 0;
    for (int mode = 0; mode < 4; mode++) {
        if (mode == 1)
            for (int i = 0; i < n; i++)
                for (char *p = names[i]; *p; p++) *p = toupper((unsigned char)*p);
        unsigned scans = 0;
        double start = now();
        for (int loop = 0; loop < 60; loop++) {
            for (int i = 0; i < n; i++) {
                struct stat st;
                int rc = lookup(mode == 2 ? AT_FDCWD : fd,
                                mode == 3 ? "no-such-package" : names[i], &st, &scans);
                if (mode == 3) assert(rc == -1);
                else assert(rc == 0 && st.st_ino == expected[i]);
            }
        }
        printf("mode=%s calls=%d scans=%u ms=%.2f\n",
               (const char *[]){"exact","fold","cwd","missing"}[mode],
               60*n, scans, now() - start);
    }
    close(fd);
}
