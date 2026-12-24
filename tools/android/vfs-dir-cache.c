/*
 * Optional Bionic directory cache for a static MSFS2024/Packages tree.
 * Build with scripts/window_vfs_cache.py build (versioned LIBC symbols).
 *
 * Exact lookups still go to libc first. On ENOENT, look for a folded ASCII
 * name and then a '?' marker. Wine still enumerates on a miss, but may
 * read the immutable entry list without another getdents64 scan.
 * A changed ctime, non-ASCII names or an exhausted budget disable reuse.
 * No eviction while streams hold pointers into the process-local arena.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#define VFS_DIR_BUCKETS 256u      /* hash table of cached directories */
#define VFS_CACHE_BYTES (16u * 1024u * 1024u)
#define VFS_GETDENTS_BUF 32768u
#define VFS_MAX_DIRS 4096u       
#define VFS_MAX_STREAMS 64u
#define VFS_MAX_PATH_LEN 1024

struct linux_dirent64 {
    uint64_t d_ino;
    int64_t  d_off;
    uint16_t d_reclen;
    uint8_t  d_type;
    char     d_name[];
};

struct vfs_slot {
    uint64_t hash;      /* 0 == empty */
    uint32_t name_off;  /* offset into arena */
    uint16_t name_len;  /* strlen without NUL */
    uint8_t  is_reparse;
    uint8_t  d_type;
};

struct vfs_entry_ref {
    uint64_t d_ino;
    uint32_t name_off;
    uint16_t name_len;
    uint8_t  d_type;
    uint8_t  pad;
};

struct vfs_dir_entry {
    struct vfs_dir_entry *next;
    uint64_t dev;
    uint64_t ino;
    struct timespec changed;
    struct vfs_slot *slots;
    size_t slot_count;
    struct vfs_entry_ref *entries;  /* full entry list for readdir() incl. "." & ".." */
    size_t entry_count;
    size_t entry_cap;
    char *arena;
    size_t arena_used;
    size_t arena_cap;
    size_t indexed_names;
    bool has_reparse;
    bool has_non_ascii;
};

/* Keep libc's actual DIR for dirfd, libc internals and uncached callers. */
struct vfs_stream {
    struct vfs_dir_entry *dir;
    size_t pos;
    DIR *handle;
    struct dirent cur;   /* returned by readdir() */
};

static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static struct vfs_dir_entry *g_dir_buckets[VFS_DIR_BUCKETS];
static size_t g_dir_count;
static size_t g_cache_bytes;
static struct vfs_stream g_streams[VFS_MAX_STREAMS];

static int g_enabled = -1;
static __thread int g_in_hook = 0;

/* Real libc pointers resolved lazily via RTLD_NEXT */
static int (*real_openat)(int, const char *, int, ...);
static int (*real_fstatat)(int, const char *, struct stat *, int);
static int (*real_stat)(const char *, struct stat *);
static int (*real_lstat)(const char *, struct stat *);
static int (*real_access)(const char *, int);
static DIR *(*real_opendir)(const char *);
static DIR *(*real_fdopendir)(int);
static struct dirent *(*real_readdir)(DIR *);
static int (*real_closedir)(DIR *);
static void (*real_rewinddir)(DIR *);
static long (*real_telldir)(DIR *);
static void (*real_seekdir)(DIR *, long);

/* The Turnip AHB shim wraps dlsym. Passing RTLD_NEXT through that
 * wrapper starts the search after the AHB shim and can select us again.
 * Query Bionic's versioned exports directly from this DSO. */
static void *next_libc(const char *name) {
#ifdef __ANDROID__
    return dlvsym(RTLD_NEXT, name, "LIBC");
#else
    return dlsym(RTLD_NEXT, name);
#endif
}

static inline void resolve_syms(void) {
    static int ready;
    if (__atomic_load_n(&ready, __ATOMIC_ACQUIRE)) return;
    if (!__atomic_load_n(&real_openat, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_openat, next_libc("openat"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_fstatat, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_fstatat, next_libc("fstatat"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_stat, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_stat, next_libc("stat"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_lstat, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_lstat, next_libc("lstat"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_access, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_access, next_libc("access"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_opendir, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_opendir, next_libc("opendir"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_fdopendir, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_fdopendir, next_libc("fdopendir"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_readdir, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_readdir, next_libc("readdir"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_rewinddir, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_rewinddir, next_libc("rewinddir"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_telldir, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_telldir, next_libc("telldir"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_seekdir, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_seekdir, next_libc("seekdir"), __ATOMIC_RELEASE);
    if (!__atomic_load_n(&real_closedir, __ATOMIC_ACQUIRE))
        __atomic_store_n(&real_closedir, next_libc("closedir"), __ATOMIC_RELEASE);
    __atomic_store_n(&ready, 1, __ATOMIC_RELEASE);
}

static inline bool cache_enabled(void) {
    int v = __atomic_load_n(&g_enabled, __ATOMIC_ACQUIRE);
    if (v >= 0) return v == 1;
    const char *env = getenv("STRATOS_VFS_CACHE");
    int on = (env && env[0] == '1' && env[1] == '\0') ? 1 : 0;
    __atomic_store_n(&g_enabled, on, __ATOMIC_RELEASE);
    return on == 1;
}

static inline unsigned char ascii_lower(unsigned char c) {
    return (c >= 'A' && c <= 'Z') ? (unsigned char)(c + 32) : c;
}

static bool is_ascii_n(const char *s, size_t n) {
    for (size_t i = 0; i < n; i++) {
        if ((unsigned char)s[i] >= 128u) return false;
    }
    return true;
}

static uint64_t fnv1a_fold(const char *s, size_t n) {
    uint64_t h = 14695981039346656037ULL;
    for (size_t i = 0; i < n; i++) {
        h ^= (uint64_t)ascii_lower((unsigned char)s[i]);
        h *= 1099511628211ULL;
    }
    return h ? h : 1ULL;
}

static int ascii_eq_fold(const char *a, size_t alen, const char *b, size_t blen) {
    if (alen != blen) return 0;
    for (size_t i = 0; i < alen; i++) {
        if (ascii_lower((unsigned char)a[i]) != ascii_lower((unsigned char)b[i]))
            return 0;
    }
    return 1;
}

/* Strictly scope caching to read-only MSFS 2024 package trees. */
static bool is_ro_package_path(const char *path) {
    if (!path || !path[0]) return false;
    if (strstr(path, "/../") || strstr(path, "/..")) {
        size_t len = strlen(path);
        if (strstr(path, "/../") || (len >= 3 && strcmp(path + len - 3, "/..") == 0))
            return false;
    }
    const char *root = strstr(path, "/MSFS2024/Packages");
    if (root) {
        char end = root[sizeof("/MSFS2024/Packages") - 1];
        return !end || end == '/';
    }
    return false;
}

static inline size_t dir_bucket_idx(uint64_t dev, uint64_t ino) {
    uint64_t h = (dev * 11400714819323198485ULL) ^ (ino * 14029467366897019727ULL);
    return (size_t)((h ^ (h >> 32)) & (VFS_DIR_BUCKETS - 1u));
}

static void dir_entry_free(struct vfs_dir_entry *d) {
    if (!d) return;
    free(d->slots);
    free(d->entries);
    free(d->arena);
    free(d);
}

static bool dir_slots_grow(struct vfs_dir_entry *d) {
    size_t ncap = d->slot_count ? d->slot_count * 2 : 64;
    struct vfs_slot *ns = calloc(ncap, sizeof(*ns));
    if (!ns) return false;
    size_t mask = ncap - 1;
    for (size_t i = 0; i < d->slot_count; i++) {
        if (!d->slots[i].hash) continue;
        size_t p = (size_t)(d->slots[i].hash & mask);
        while (ns[p].hash) p = (p + 1) & mask;
        ns[p] = d->slots[i];
    }
    free(d->slots);
    d->slots = ns;
    d->slot_count = ncap;
    return true;
}

static bool dir_add_item(struct vfs_dir_entry *d, const char *name, size_t len,
                         uint64_t ino, uint8_t d_type) {
    if (d->entry_count >= 65536 || d->arena_used + len + 1 > VFS_CACHE_BYTES ||
        len == 0 || len >= UINT16_MAX || len >= sizeof(((struct dirent *)0)->d_name))
        return false;
    if (d->arena_used + len + 1 > d->arena_cap) {
        size_t ncap = d->arena_cap ? d->arena_cap * 2 : 4096;
        while (ncap < d->arena_used + len + 1) ncap *= 2;
        char *na = realloc(d->arena, ncap);
        if (!na) return false;
        d->arena = na;
        d->arena_cap = ncap;
    }
    uint32_t off = (uint32_t)d->arena_used;
    memcpy(d->arena + off, name, len);
    d->arena[off + len] = '\0';
    d->arena_used += len + 1;

    if (d->entry_count == d->entry_cap) {
        size_t ncap = d->entry_cap ? d->entry_cap * 2 : 64;
        struct vfs_entry_ref *ne = realloc(d->entries, ncap * sizeof(*ne));
        if (!ne) return false;
        d->entries = ne;
        d->entry_cap = ncap;
    }
    d->entries[d->entry_count].d_ino = ino;
    d->entries[d->entry_count].name_off = off;
    d->entries[d->entry_count].name_len = (uint16_t)len;
    d->entries[d->entry_count].d_type = d_type;
    d->entries[d->entry_count].pad = 0;
    d->entry_count++;

    /* Skip "." and ".." from the lookup hash table, keep them in entries[] for readdir(). */
    if ((len == 1 && name[0] == '.') || (len == 2 && name[0] == '.' && name[1] == '.'))
        return true;

    if ((d->indexed_names + 1) * 2 > d->slot_count) {
        if (!dir_slots_grow(d)) return false;
    }
    uint64_t h = fnv1a_fold(name, len);
    size_t mask = d->slot_count - 1;
    size_t p = (size_t)(h & mask);
    while (d->slots[p].hash) p = (p + 1) & mask;
    uint8_t is_rep = (name[len - 1] == '?') ? 1 : 0;
    if (is_rep) d->has_reparse = true;
    if (!is_ascii_n(name, len)) d->has_non_ascii = true;

    d->slots[p].hash = h;
    d->slots[p].name_off = off;
    d->slots[p].name_len = (uint16_t)len;
    d->slots[p].is_reparse = is_rep;
    d->slots[p].d_type = d_type;
    d->indexed_names++;
    return true;
}

static bool unchanged(const struct vfs_dir_entry *d, const struct stat *st) {
    return d->changed.tv_sec == st->st_ctim.tv_sec && d->changed.tv_nsec == st->st_ctim.tv_nsec;
}

/* fd numbers can be recycled by dup2 or a libc-internal close. Only cache
 * by filesystem identity. Check the canonical path once, on a cold miss. */
static struct vfs_dir_entry *get_or_build_dir(int dir_fd) {
    struct stat st;
    if ((dir_fd == AT_FDCWD ? real_fstatat(dir_fd, ".", &st, 0) : fstat(dir_fd, &st)) != 0) return NULL;
    uint64_t dev = st.st_dev, ino = st.st_ino;
    size_t b = dir_bucket_idx(dev, ino);
    pthread_mutex_lock(&g_lock);
    for (struct vfs_dir_entry *cur = g_dir_buckets[b]; cur; cur = cur->next) {
        if (cur->dev == dev && cur->ino == ino) {
            pthread_mutex_unlock(&g_lock);
            return unchanged(cur, &st) ? cur : NULL;
        }
    }
    if (g_dir_count >= VFS_MAX_DIRS) {
        pthread_mutex_unlock(&g_lock);
        return NULL;
    }
    pthread_mutex_unlock(&g_lock);

    char path[VFS_MAX_PATH_LEN];
    if (dir_fd == AT_FDCWD) {
        if (!getcwd(path, sizeof(path))) return NULL;
    } else {
        char link[64];
        snprintf(link, sizeof(link), "/proc/self/fd/%d", dir_fd);
        ssize_t len = readlink(link, path, sizeof(path));
        if (len <= 0 || (size_t)len >= sizeof(path)) return NULL;
        path[len] = 0;
    }
    if (!is_ro_package_path(path)) return NULL;

    /* Scan directory outside global lock via direct SYS_getdents64. */
    int scan_fd = (int)syscall(SYS_openat, dir_fd, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
    if (scan_fd < 0) return NULL;

    struct vfs_dir_entry *d = calloc(1, sizeof(*d));
    char *buf = malloc(VFS_GETDENTS_BUF);
    if (!d || !buf) {
        free(buf);
        dir_entry_free(d);
        syscall(SYS_close, scan_fd);
        return NULL;
    }
    d->changed = st.st_ctim;
    d->dev = dev;
    d->ino = ino;

    bool ok = true;
    while (ok) {
        long nread = syscall(SYS_getdents64, scan_fd, buf, VFS_GETDENTS_BUF);
        if (nread < 0) {
            if (errno == EINTR) continue;
            ok = false;
            break;
        }
        if (nread == 0) break;
        for (long off = 0; off < nread;) {
            struct linux_dirent64 *ld = (struct linux_dirent64 *)(buf + off);
            size_t len = strlen(ld->d_name);
            if (!dir_add_item(d, ld->d_name, len, ld->d_ino, ld->d_type)) {
                ok = false;
                break;
            }
            off += ld->d_reclen;
        }
    }
    struct stat after;
    if (fstat(scan_fd, &after) || after.st_ino != st.st_ino || after.st_dev != st.st_dev ||
        !unchanged(d, &after)) ok = false;
    free(buf);
    syscall(SYS_close, scan_fd);
    if (!ok) {
        dir_entry_free(d);
        return NULL;
    }

    if (d->arena_used > 0 && d->arena_used < d->arena_cap) {
        char *na = realloc(d->arena, d->arena_used);
        if (na) {
            d->arena = na;
            d->arena_cap = d->arena_used;
        }
    }

    pthread_mutex_lock(&g_lock);
    for (struct vfs_dir_entry *cur = g_dir_buckets[b]; cur; cur = cur->next) {
        if (cur->dev == dev && cur->ino == ino) {
            pthread_mutex_unlock(&g_lock);
            dir_entry_free(d);
            return unchanged(cur, &st) ? cur : NULL;
        }
    }
    size_t bytes = sizeof(*d) + d->arena_cap + d->entry_cap * sizeof(*d->entries)
                   + d->slot_count * sizeof(*d->slots);
    if (g_dir_count >= VFS_MAX_DIRS || bytes > VFS_CACHE_BYTES - g_cache_bytes) {
        pthread_mutex_unlock(&g_lock);
        dir_entry_free(d);
        return NULL;
    }
    g_cache_bytes += bytes;
    d->next = g_dir_buckets[b];
    g_dir_buckets[b] = d;
    g_dir_count++;
    pthread_mutex_unlock(&g_lock);
    return d;
}

static const char *dir_find_one(const struct vfs_dir_entry *d, const char *name, size_t len) {
    if (!d || d->slot_count == 0 || d->has_non_ascii || !is_ascii_n(name, len))
        return NULL;
    uint64_t h = fnv1a_fold(name, len);
    size_t mask = d->slot_count - 1;
    size_t p = (size_t)(h & mask);
    while (d->slots[p].hash) {
        if (d->slots[p].hash == h && d->slots[p].name_len == len) {
            const char *cand = d->arena + d->slots[p].name_off;
            if (ascii_eq_fold(cand, len, name, len))
                return cand;
        }
        p = (p + 1) & mask;
    }
    return NULL;
}

/* Split "path" into parent directory + final basename (only for single-miss retry). */
static bool try_resolve_case_folded(int dir_fd, const char *path, char *resolved, size_t res_sz) {
    if (!path || !path[0]) return false;
    size_t plen = strlen(path);
    if (plen == 0 || plen >= VFS_MAX_PATH_LEN || path[plen - 1] == '/') return false;

    const char *slash = strrchr(path, '/');
    const char *base = slash ? slash + 1 : path;
    size_t blen = strlen(base);
    if (blen == 0 || blen >= 255 || !is_ascii_n(base, blen)) return false;

    int parent_fd = dir_fd;
    if (slash) {
        size_t len = slash == path ? 1 : (size_t)(slash - path);
        char parent[VFS_MAX_PATH_LEN];
        memcpy(parent, path, len);
        parent[len] = 0;
        if (strstr(path, "../") || (path[0] == '/' && !is_ro_package_path(parent))) return false;
        parent_fd = (int)syscall(SYS_openat, dir_fd, parent, O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
        if (parent_fd < 0) return false;
    }
    struct vfs_dir_entry *d = get_or_build_dir(parent_fd);
    if (slash) syscall(SYS_close, parent_fd);
    if (!d || d->has_non_ascii) return false;

    const char *hit = dir_find_one(d, base, blen);
    if (!hit && d->has_reparse && base[blen - 1] != '?') {
        char rep[260];
        memcpy(rep, base, blen);
        rep[blen] = '?';
        rep[blen + 1] = '\0';
        hit = dir_find_one(d, rep, blen + 1);
    }
    if (!hit || strcmp(hit, base) == 0) return false;

    if (!slash) {
        size_t hlen = strlen(hit);
        if (hlen >= res_sz) return false;
        memcpy(resolved, hit, hlen + 1);
    } else {
        size_t dir_len = (slash == path) ? 1 : (size_t)(slash - path);
        int n = snprintf(resolved, res_sz, "%.*s%s%s",
                         (int)dir_len, path, (slash == path) ? "" : "/", hit);
        if (n < 0 || (size_t)n >= res_sz) return false;
    }
    return true;
}

/* A collision only costs a cache miss. A stream stays in its slot until
 * closedir. Independent streams do not contend during enumeration. */
static struct vfs_stream *stream_slot(DIR *dir) {
    return &g_streams[(((uintptr_t)dir >> 4) * 2654435761u >> 26) % VFS_MAX_STREAMS];
}

static struct vfs_stream *stream_lookup(DIR *dir) {
    struct vfs_stream *slot = stream_slot(dir);
    return __atomic_load_n(&slot->handle, __ATOMIC_ACQUIRE) == dir ? slot : NULL;
}

static DIR *track_stream(DIR *dir) {
    if (!dir || !cache_enabled() || g_in_hook) return dir;
    int saved = errno;
    g_in_hook = 1;
    int fd = dirfd(dir);
    struct vfs_stream *slot = stream_slot(dir);
    if (!__atomic_load_n(&slot->handle, __ATOMIC_ACQUIRE) && lseek(fd, 0, SEEK_CUR) == 0) {
        struct vfs_dir_entry *d = get_or_build_dir(fd);
        if (d && !d->has_non_ascii) {
            pthread_mutex_lock(&g_lock);
            if (!__atomic_load_n(&slot->handle, __ATOMIC_ACQUIRE)) {
                slot->dir = d;
                slot->pos = 0;
                __atomic_store_n(&slot->handle, dir, __ATOMIC_RELEASE);
            }
            pthread_mutex_unlock(&g_lock);
        }
    }
    g_in_hook = 0;
    errno = saved;
    return dir;
}

/* =========================================================================
 * Exported LD_PRELOAD Interceptors
 * ========================================================================= */

int openat(int dirfd, const char *pathname, int flags, ...) {
    resolve_syms();
    mode_t mode = 0;
    bool has_mode = (flags & O_CREAT) != 0;
#ifdef O_TMPFILE
    if ((flags & O_TMPFILE) == O_TMPFILE) has_mode = true;
#endif
    if (has_mode) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }

    int incoming_errno = errno;
    int fd = has_mode ? real_openat(dirfd, pathname, flags, mode)
                      : real_openat(dirfd, pathname, flags);

    if (!cache_enabled() || g_in_hook) return fd;

    int saved_errno = errno;
    g_in_hook = 1;
    if (fd < 0 && saved_errno == ENOENT && !has_mode && !(flags & (O_ACCMODE | O_TRUNC)) && pathname) {
        char resolved[VFS_MAX_PATH_LEN];
        if (try_resolve_case_folded(dirfd, pathname, resolved, sizeof(resolved))) {
            int rfd = real_openat(dirfd, resolved, flags);
            if (rfd >= 0) {
                fd = rfd;
                saved_errno = incoming_errno;
            }
        }
    }
    g_in_hook = 0;
    errno = saved_errno;
    return fd;
}

int fstatat(int dirfd, const char *pathname, struct stat *statbuf, int flags) {
    resolve_syms();
    int incoming_errno = errno;
    int rc = real_fstatat(dirfd, pathname, statbuf, flags);
    if (rc == 0 || !cache_enabled() || g_in_hook || errno != ENOENT)
        return rc;

    int saved_errno = errno;
    g_in_hook = 1;
    char resolved[VFS_MAX_PATH_LEN];
    if (try_resolve_case_folded(dirfd, pathname, resolved, sizeof(resolved))) {
        if (real_fstatat(dirfd, resolved, statbuf, flags) == 0) {
            rc = 0;
            saved_errno = incoming_errno;
        }
    }
    g_in_hook = 0;
    errno = saved_errno;
    return rc;
}

int stat(const char *pathname, struct stat *statbuf) {
    resolve_syms();
    int incoming_errno = errno;
    int rc = real_stat(pathname, statbuf);
    if (rc == 0 || !cache_enabled() || g_in_hook || errno != ENOENT)
        return rc;

    int saved_errno = errno;
    g_in_hook = 1;
    char resolved[VFS_MAX_PATH_LEN];
    if (try_resolve_case_folded(AT_FDCWD, pathname, resolved, sizeof(resolved))) {
        if (real_stat(resolved, statbuf) == 0) {
            rc = 0;
            saved_errno = incoming_errno;
        }
    }
    g_in_hook = 0;
    errno = saved_errno;
    return rc;
}

int lstat(const char *pathname, struct stat *statbuf) {
    resolve_syms();
    int incoming_errno = errno;
    int rc = real_lstat(pathname, statbuf);
    if (rc == 0 || !cache_enabled() || g_in_hook || errno != ENOENT)
        return rc;

    int saved_errno = errno;
    g_in_hook = 1;
    char resolved[VFS_MAX_PATH_LEN];
    if (try_resolve_case_folded(AT_FDCWD, pathname, resolved, sizeof(resolved))) {
        if (real_lstat(resolved, statbuf) == 0) {
            rc = 0;
            saved_errno = incoming_errno;
        }
    }
    g_in_hook = 0;
    errno = saved_errno;
    return rc;
}

int access(const char *pathname, int mode) {
    resolve_syms();
    int incoming_errno = errno;
    int rc = real_access(pathname, mode);
    if (rc == 0 || !cache_enabled() || g_in_hook || errno != ENOENT)
        return rc;

    int saved_errno = errno;
    g_in_hook = 1;
    char resolved[VFS_MAX_PATH_LEN];
    if (try_resolve_case_folded(AT_FDCWD, pathname, resolved, sizeof(resolved))) {
        if (real_access(resolved, mode) == 0) {
            rc = 0;
            saved_errno = incoming_errno;
        }
    }
    g_in_hook = 0;
    errno = saved_errno;
    return rc;
}

DIR *opendir(const char *name) {
    resolve_syms();
    DIR *dir = real_opendir(name);
    return is_ro_package_path(name) ? track_stream(dir) : dir;
}

DIR *fdopendir(int fd) {
    resolve_syms();
    return track_stream(real_fdopendir(fd));
}

void rewinddir(DIR *dir) {
    struct vfs_stream *sd = stream_lookup(dir);
    if (sd) sd->pos = 0;
    else { resolve_syms(); real_rewinddir(dir); }
}

long telldir(DIR *dir) {
    struct vfs_stream *sd = stream_lookup(dir);
    if (sd) return (long)sd->pos;
    resolve_syms();
    return real_telldir(dir);
}

void seekdir(DIR *dir, long pos) {
    struct vfs_stream *sd = stream_lookup(dir);
    if (sd) {
        if (pos >= 0 && (size_t)pos <= sd->dir->entry_count) sd->pos = (size_t)pos;
    } else { resolve_syms(); real_seekdir(dir, pos); }
}

struct dirent *readdir(DIR *dirp) {
    struct vfs_stream *sd = stream_lookup(dirp);
    if (!sd) {
        resolve_syms();
        return real_readdir(dirp);
    }
    /* Preserve caller errno on EOF (matches POSIX / Bionic contract). */
    if (sd->pos >= sd->dir->entry_count)
        return NULL;

    const struct vfs_entry_ref *ref = &sd->dir->entries[sd->pos++];
    sd->cur.d_ino = (ino_t)ref->d_ino;
    sd->cur.d_off = (off_t)sd->pos;
    sd->cur.d_reclen = (unsigned short)sizeof(sd->cur);
    sd->cur.d_type = ref->d_type;
    memcpy(sd->cur.d_name, sd->dir->arena + ref->name_off, ref->name_len);
    sd->cur.d_name[ref->name_len] = '\0';
    return &sd->cur;
}

#if defined(__LP64__)
_Static_assert(sizeof(struct dirent64) == sizeof(struct dirent), "64-bit directory layout");
struct dirent64 *readdir64(DIR *dir) {
    return (struct dirent64 *)readdir(dir);
}
#endif

int closedir(DIR *dirp) {
    struct vfs_stream *sd = stream_lookup(dirp);
    if (sd) __atomic_store_n(&sd->handle, NULL, __ATOMIC_RELEASE);
    resolve_syms();
    return real_closedir(dirp);
}
