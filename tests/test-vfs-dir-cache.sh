#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

cat > "$work/test_driver.c" <<'EOF'
#define _GNU_SOURCE
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void touch(const char *path) {
    int fd = open(path, O_CREAT | O_EXCL | O_WRONLY, 0600);
    assert(fd >= 0 && close(fd) == 0);
}

int main(void) {
    char base[] = "/tmp/stratos-vfs-preload-XXXXXX";
    assert(mkdtemp(base) != NULL);

    char pkg[512], rw[512], p[1024];
    snprintf(pkg, sizeof(pkg), "%s/MSFS2024/Packages/Official/sample-pkg", base);
    snprintf(rw, sizeof(rw), "%s/Writable", base);
    char cmd[1024];
    snprintf(cmd, sizeof(cmd), "mkdir -p '%s' '%s'", pkg, rw);
    assert(system(cmd) == 0);

    snprintf(p, sizeof(p), "%s/Texture_001.KTX2", pkg); touch(p);
    snprintf(p, sizeof(p), "%s/Manifest.json", pkg); touch(p);
    snprintf(p, sizeof(p), "%s/nONE000.txt?", pkg); touch(p);
    snprintf(p, sizeof(p), "%s/BothCase.cfg", pkg); touch(p);
    snprintf(p, sizeof(p), "%s/bOTHcASE.cfg?", pkg); touch(p);
    snprintf(p, sizeof(p), "%s/CaseFile.txt", rw); touch(p);

    struct stat st;
    /* 1. Exact & case-mismatched stat/lstat/access/openat in RO package tree */
    snprintf(p, sizeof(p), "%s/Texture_001.KTX2", pkg);
    assert(stat(p, &st) == 0);
    snprintf(p, sizeof(p), "%s/tExTuRe_001.ktx2", pkg);
    errno = EBADF;
    assert(stat(p, &st) == 0 && errno == EBADF);
    assert(lstat(p, &st) == 0);
    assert(access(p, F_OK) == 0);
    int fd = openat(AT_FDCWD, p, O_RDONLY);
    assert(fd >= 0 && close(fd) == 0);

    /* 2. Case-mismatched reparse marker '?' hit */
    snprintf(p, sizeof(p), "%s/None000.txt", pkg);
    assert(stat(p, &st) == 0);

    /* 3. Ordinary name wins over '?' marker */
    int dfd = openat(AT_FDCWD, pkg, O_RDONLY | O_DIRECTORY);
    assert(dfd >= 0);
    assert(fstatat(dfd, "bothcase.cfg", &st, 0) == 0);
    assert(fstatat(dfd, "Missing_File.xml", &st, 0) < 0 && errno == ENOENT);

    /* 4. Full readdir() enumeration via fdopendir() preserves every entry (FindFirstFileW) */
    DIR *dir = fdopendir(dfd);
    assert(dir != NULL);
    int seen = 0, saw_tex = 0, saw_manifest = 0, saw_dot = 0, saw_dotdot = 0;
    struct dirent *de;
    errno = EINVAL;
    while ((de = readdir(dir)) != NULL) {
        seen++;
        if (strcmp(de->d_name, "Texture_001.KTX2") == 0) saw_tex = 1;
        if (strcmp(de->d_name, "Manifest.json") == 0) saw_manifest = 1;
        if (strcmp(de->d_name, ".") == 0) saw_dot = 1;
        if (strcmp(de->d_name, "..") == 0) saw_dotdot = 1;
    }
    assert(errno == EINVAL); /* errno preserved across EOF */
    assert(seen == 7 && saw_tex && saw_manifest && saw_dot && saw_dotdot);
    assert(closedir(dir) == 0);

    /* 5. Second opendir() serves from cache and still sees every entry */
    dir = opendir(pkg);
    assert(dir != NULL);
    int seen2 = 0;
    while ((de = readdir(dir)) != NULL) seen2++;
    assert(seen2 == 7);
    assert(dirfd(dir) >= 0);
    rewinddir(dir);
    assert(readdir(dir));
    long pos = telldir(dir);
    de = readdir(dir);
    assert(de);
    char entry[256];
    strcpy(entry, de->d_name);
    seekdir(dir, pos);
    assert(!strcmp(entry, readdir64(dir)->d_name));
    assert(closedir(dir) == 0);

    /* 6. Writable dir MUST bypass case-folding cache */
    snprintf(p, sizeof(p), "%s/casefile.txt", rw);
    assert(stat(p, &st) < 0 && errno == ENOENT);

    int cwd = open(".", O_DIRECTORY | O_RDONLY);
    assert(cwd >= 0 && !chdir(pkg));
    assert(fstatat(AT_FDCWD, "manifest.JSON", &st, 0) == 0);
    assert(openat(AT_FDCWD, "manifest.JSON", O_WRONLY | O_TRUNC) < 0 && errno == ENOENT);
    assert(!fchdir(cwd) && !close(cwd));

    /* dup2 silently closes the original fd, bypassing close interposition. */
    dfd = openat(AT_FDCWD, pkg, O_DIRECTORY | O_RDONLY);
    int other = open(rw, O_DIRECTORY | O_RDONLY);
    assert(dfd >= 0 && other >= 0);
    assert(!fstatat(dfd, "manifest.json", &st, 0));
    assert(dup2(other, dfd) == dfd);
    dir = fdopendir(dfd);
    assert(dir);
    int count = 0;
    while ((de = readdir(dir))) {
        assert(strcmp(de->d_name, "Manifest.json"));
        count += !strcmp(de->d_name, "CaseFile.txt");
    }
    assert(count == 1 && !closedir(dir) && !close(other));

    /* A changed directory must fall back to live enumeration. */
    usleep(10000);
    snprintf(p, sizeof(p), "%s/added", pkg);
    touch(p);
    dir = opendir(pkg);
    assert(dir);
    count = 0;
    while ((de = readdir(dir))) count += !strcmp(de->d_name, "added");
    assert(count == 1 && !closedir(dir));

    snprintf(cmd, sizeof(cmd), "rm -rf '%s'", base);
    assert(system(cmd) == 0);
    puts("VFS_PRELOAD_TEST=PASS");
    return 0;
}
EOF

echo "=== Host -O2 LD_PRELOAD test ==="
clang -std=c11 -O2 -fPIC -shared -Wall -Wextra -Werror tools/android/vfs-dir-cache.c -ldl -lpthread -o "$work/libvfs.so"
clang -std=c11 -O2 -Wall -Wextra -Werror "$work/test_driver.c" -o "$work/test_driver"
STRATOS_VFS_CACHE=1 LD_PRELOAD="$work/libvfs.so" "$work/test_driver"

echo "=== Host ASan+UBSan direct link test ==="
clang -std=c11 -O1 -g -fsanitize=address,undefined -shared-libasan -fno-omit-frame-pointer -Wall -Wextra -Werror \
    -fPIC -shared tools/android/vfs-dir-cache.c -ldl -lpthread -o "$work/libvfs_asan.so"
clang -std=c11 -O1 -g -fsanitize=address,undefined -shared-libasan -fno-omit-frame-pointer -Wall -Wextra -Werror \
    "$work/test_driver.c" -o "$work/test_driver_asan"
ASAN_LIB=$(clang -print-file-name=libclang_rt.asan-x86_64.so)
STRATOS_VFS_CACHE=1 ASAN_OPTIONS=detect_leaks=0 LD_PRELOAD="$ASAN_LIB:$work/libvfs_asan.so" "$work/test_driver_asan"

echo "=== NDK r27 Bionic build check ==="
python3 -B scripts/window_vfs_cache.py build
file build/vfs-cache/libstratos_vfs_cache.so | grep -F "ARM aarch64"

echo "=== Companion Wine patch check ==="
git -C external/Proton/wine apply --check "$root/patches/wine/ro-package-dir-cache.patch"
echo "ALL VFS CACHE CHECKS PASSED"
