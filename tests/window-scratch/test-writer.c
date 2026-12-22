// Compile the patched writer and aggregate helpers against deterministic clock/file/lock stand-ins.
#include <assert.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include "window_scratch_stats.h"
#include "window_alloc_stats.h"

typedef pthread_rwlock_t SRWLOCK;
typedef long LONG;
typedef unsigned long DWORD;
struct mock_file
{
    char name[260], bytes[32768];
    size_t used, writes;
    bool closed;
};
typedef struct mock_file *HANDLE;
#define INVALID_HANDLE_VALUE ((HANDLE)(uintptr_t)-1)
#define MAX_PATH 260
#define GENERIC_WRITE 1
#define FILE_SHARE_READ 2
#define CREATE_NEW 3
#define FILE_ATTRIBUTE_NORMAL 4
#define WARN(...) ((void)0)
#define VKD3D_SCRATCH_POOL_KIND_DEVICE_STORAGE 0
#define VKD3D_SCRATCH_POOL_KIND_INDIRECT_PREPROCESS 1
#define VKD3D_SCRATCH_POOL_KIND_UNIFORM_UPLOAD 2
#define VKD3D_SCRATCH_POOL_KIND_COUNT 3
#define InitializeSRWLock(p) ((void)pthread_rwlock_init(p, NULL))
#define AcquireSRWLockShared(p) ((void)pthread_rwlock_rdlock(p))
#define TryAcquireSRWLockShared(p) (!pthread_rwlock_tryrdlock(p))
#define ReleaseSRWLockShared(p) ((void)pthread_rwlock_unlock(p))
#define TryAcquireSRWLockExclusive(p) (!pthread_rwlock_trywrlock(p))
#define ReleaseSRWLockExclusive(p) ((void)pthread_rwlock_unlock(p))
#define vkd3d_calloc calloc
#define vkd3d_free free
#define vkd3d_atomic_uint64_increment(p, o) __atomic_add_fetch((p), 1, __ATOMIC_RELAXED)
#define vkd3d_atomic_uint64_load_explicit(p, o) __atomic_load_n((p), __ATOMIC_RELAXED)
static struct mock_file files[2];
static uint64_t elapsed;
static bool fail_scratch;
static const char *enabled;
static unsigned long GetCurrentProcessId(void) { return 17; }
static uint64_t GetTickCount64(void) { return elapsed; }
static uint64_t vkd3d_get_current_time_ns(void) { return elapsed * UINT64_C(1000000); }
static LONG InterlockedIncrement(LONG *p) { return ++*p; }
static bool vkd3d_get_env_var(const char *key, char *s, size_t n)
{
    assert(!strcmp(key, "VKD3D_WINDOW_ALLOC_STATS"));
    if (!enabled)
        return false;
    snprintf(s, n, "%s", enabled);
    return true;
}
static HANDLE CreateFileA(const char *name, int access, int sharing, void *security, int creation, int attrs,
                          void *template)
{
    assert(access == GENERIC_WRITE && sharing == FILE_SHARE_READ && !security && creation == CREATE_NEW &&
           attrs == FILE_ATTRIBUTE_NORMAL && !template);
    bool scratch = strstr(name, "window-scratch-") != NULL;
    HANDLE h = &files[scratch];
    assert(!h->name[0]);
    snprintf(h->name, sizeof(h->name), "%s", name);
    return h;
}
static bool WriteFile(HANDLE h, const char *s, DWORD n, DWORD *written, void *overlapped)
{
    assert(!h->closed && !overlapped);
    if (fail_scratch && h == &files[1])
    {
        *written = 0;
        return false;
    }
    assert(h->used + n < sizeof(h->bytes));
    memcpy(h->bytes + h->used, s, n);
    h->used += n;
    h->bytes[h->used] = '\0';
    ++h->writes;
    *written = n;
    return true;
}
static bool CloseHandle(HANDLE h)
{
    assert(!h->closed);
    h->closed = true;
    return true;
}
struct window_alloc_trace;
struct d3d12_device
{
    struct
    {
        SRWLOCK lock;
    } mutex;
    struct
    {
        bool window_pace_enabled;
    } memory_info;
    struct window_alloc_trace *window_alloc_trace;
};
#include "writer.inc"

static void *creator(void *arg)
{
    struct window_alloc_trace *trace = arg;
    for (int i = 0; i < 10000; i++)
        vkd3d_window_scratch_created(trace, 0);
    return NULL;
}
static void run_test(bool inject_failure)
{
    struct d3d12_device device = {0};
    struct window_alloc_trace *trace;
    memset(files, 0, sizeof(files));
    elapsed = 1000;
    fail_scratch = inject_failure;
    InitializeSRWLock(&device.mutex.lock);
    const char *modes[] = {NULL, "0", "true", "01"};
    for (size_t k = 0; k < 4; k++)
    {
        enabled = modes[k];
        vkd3d_window_alloc_init(&device);
        assert(!device.window_alloc_trace);
        vkd3d_window_alloc_present(&device);
        assert(!files[0].writes && !files[1].writes);
    }
    enabled = "1";
    vkd3d_window_alloc_init(&device);
    trace = device.window_alloc_trace;
    assert(trace);
    pthread_t threads[4];
    for (int i = 0; i < 4; i++)
        assert(!pthread_create(&threads[i], NULL, creator, trace));
    for (int i = 0; i < 4; i++)
        assert(!pthread_join(threads[i], NULL));
    // Simulate the existing lock scope of successful pool push/take; sizes can include driver padding.
    assert(!pthread_rwlock_wrlock(&device.mutex.lock));
    vkd3d_window_scratch_put(trace, 0, 4096);
    vkd3d_window_scratch_put(trace, 0, 8192);
    vkd3d_window_scratch_take(trace, 0, 4096);
    vkd3d_window_scratch_put(trace, 1, 65536);
    vkd3d_window_scratch_created(trace, 1);
    vkd3d_window_scratch_created(trace, 2); // successful oversized build, not cached
    // Present while the device lock is busy: parent writes normally and scratch skips.
    vkd3d_window_alloc_present(&device);
    assert(files[0].writes == 2 && !files[1].writes);
    assert(!pthread_rwlock_unlock(&device.mutex.lock));
    elapsed = 2000;
    vkd3d_window_alloc_present(&device);
    if (!inject_failure)
    {
        assert(files[1].writes == 2);
        assert(!strncmp(files[1].bytes, window_scratch_header, strlen(window_scratch_header)));
        assert(
            strstr(files[1].bytes, "2000000000,2,0,1,8192,2,12288,1,40000,1,65536,1,65536,0,1,0,0,0,0,0,1\n"));
        assert(!strcmp(strstr(files[0].name, "-17-"), strstr(files[1].name, "-17-")));
    }
    else
        assert(files[1].closed && !files[1].writes);
    for (unsigned i = 0; i < 4999; ++i)
    {
        elapsed = 2000 + i;
        vkd3d_window_alloc_present(&device);
    }
    assert(files[1].writes == (inject_failure ? 0 : 2));
    elapsed = 7000;
    vkd3d_window_alloc_present(&device);
    assert(files[1].writes == (inject_failure ? 0 : 3));
    for (unsigned i = 0; i < 3; i++)
        vkd3d_window_scratch_drained(trace, i);
    elapsed = 7100;
    vkd3d_window_alloc_cleanup(&device);
    assert(!device.window_alloc_trace && files[0].closed && files[1].closed);
    assert(files[0].writes == 9);
    if (!inject_failure)
        assert(strstr(files[1].bytes, "7100000000,8,1,0,0,2,12288,1,40000,0,0,1,65536,0,1,0,0,0,0,0,1\n"));
    assert(!pthread_rwlock_destroy(&device.mutex.lock));
}
int main(void)
{
    struct window_scratch_sample pools[3] = {0};
    char row[640];
    size_t n = window_scratch_row(row, sizeof(row), pools, UINT64_MAX, UINT64_MAX, true);
    assert(n && window_scratch_row(row, n, pools, UINT64_MAX, UINT64_MAX, true) == 0);
    run_test(false);
    run_test(true);
    puts("scratch observer: exact CSV counters, concurrency, try-lock, throttle, teardown and file isolation "
         "passed");
}
