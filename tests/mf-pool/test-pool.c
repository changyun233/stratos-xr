/* Compile the production pool header with instrumented host COM buffers. */
#include "fixture.h"

#define calloc fixture_calloc
#define free fixture_free
#include "mf_pool.h"
#undef free
#undef calloc

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #expr); abort(); \
} } while (0)

static const WCHAR *environment = L"1", *module_name = L"C:\\tests\\MF4KProbe.exe";
static _Thread_local DWORD last_error;
static atomic_uint allocations, releases, live_buffers, heap_live, create_calls, reports;
static atomic_bool fail_calloc, fail_create, fail_reset, fail_lock;

struct backing {
    IMFMediaBuffer iface;
    atomic_uint refs;
    DWORD max, current;
    bool locked;
    BYTE data[];
};

static DWORD GetLastError(void) { return last_error; }
static void SetLastError(DWORD value) { last_error = value; }

static DWORD get_string(const WCHAR *value, WCHAR *out, DWORD capacity, bool env)
{
    last_error = 203;
    if (!value) return 0;
    DWORD length = (DWORD)wcslen(value);
    if (length >= capacity) return env ? length + 1 : capacity;
    memcpy(out, value, (length + 1) * sizeof(*out));
    return length;
}

static DWORD GetEnvironmentVariableW(const WCHAR *key, WCHAR *out, DWORD capacity)
{
    CHECK(!wcscmp(key, L"STRATOS_MF_POOL"));
    return get_string(environment, out, capacity, true);
}

static DWORD GetModuleFileNameW(void *module, WCHAR *out, DWORD capacity)
{
    CHECK(!module);
    return get_string(module_name, out, capacity, false);
}

static void fixture_message(const char *format, ...)
{
    CHECK(!fixture_locks);
    char message[120];
    va_list args;
    va_start(args, format);
    int length = vsnprintf(message, sizeof(message), format, args);
    va_end(args);
    CHECK(length > 0 && length < (int)sizeof(message));
    CHECK(strstr(message, "stratos-mf-pool v=1") == message);
    ++reports;
    last_error = 8;
}

static void *fixture_calloc(size_t count, size_t bytes)
{
    CHECK(!fixture_locks);
    if (atomic_exchange(&fail_calloc, false)) return NULL;
    void *data = calloc(count, bytes);
    CHECK(data);
    ++heap_live;
    return data;
}

static void fixture_free(void *data)
{
    CHECK(!fixture_locks);
    if (data) CHECK(atomic_fetch_sub(&heap_live, 1) > 0);
    free(data);
}

static struct backing *backing(IMFMediaBuffer *iface)
{
    CHECK(!fixture_locks);
    return CONTAINING_RECORD(iface, struct backing, iface);
}

static ULONG backing_addref(IMFMediaBuffer *iface)
{
    return atomic_fetch_add(&backing(iface)->refs, 1) + 1;
}

static HRESULT backing_query(IMFMediaBuffer *iface, REFIID iid, void **out)
{
    if (!out) return E_POINTER;
    *out = NULL;
    if (!IsEqualIID(iid, &IID_IUnknown) && !IsEqualIID(iid, &IID_IMFMediaBuffer)) return E_NOINTERFACE;
    backing_addref(iface);
    *out = iface;
    return S_OK;
}

static ULONG backing_release(IMFMediaBuffer *iface)
{
    struct backing *buffer = backing(iface);
    unsigned int refs = atomic_fetch_sub(&buffer->refs, 1);
    CHECK(refs > 0);
    if (refs == 1) {
        CHECK(!buffer->locked);
        CHECK(atomic_fetch_sub(&live_buffers, 1) > 0);
        ++releases;
        free(buffer);
    }
    return refs - 1;
}

static HRESULT backing_lock(IMFMediaBuffer *iface, BYTE **data, DWORD *max, DWORD *current)
{
    struct backing *buffer = backing(iface);
    if (atomic_exchange(&fail_lock, false)) return E_FAIL;
    CHECK(!buffer->locked);
    buffer->locked = true;
    *data = buffer->data;
    if (max) *max = buffer->max;
    if (current) *current = buffer->current;
    return S_OK;
}

static HRESULT backing_unlock(IMFMediaBuffer *iface)
{
    struct backing *buffer = backing(iface);
    CHECK(buffer->locked);
    buffer->locked = false;
    return S_OK;
}

static HRESULT backing_length(IMFMediaBuffer *iface, DWORD *length)
{
    *length = backing(iface)->current;
    return S_OK;
}

static HRESULT backing_set_length(IMFMediaBuffer *iface, DWORD length)
{
    struct backing *buffer = backing(iface);
    if (!length && atomic_exchange(&fail_reset, false)) return E_FAIL;
    if (length > buffer->max) return E_INVALIDARG;
    buffer->current = length;
    return S_OK;
}

static HRESULT backing_capacity(IMFMediaBuffer *iface, DWORD *length)
{
    *length = backing(iface)->max;
    return S_OK;
}

static const IMFMediaBufferVtbl backing_vtbl = {backing_query, backing_addref, backing_release, backing_lock, backing_unlock,
                                              backing_length, backing_set_length, backing_capacity};

static HRESULT MFCreateMemoryBuffer(DWORD size, IMFMediaBuffer **out)
{
    CHECK(!fixture_locks);
    ++create_calls;
    *out = NULL;
    if (atomic_exchange(&fail_create, false)) return E_OUTOFMEMORY;
    struct backing *buffer = malloc(sizeof(*buffer) + size);
    CHECK(buffer);
    *buffer = (struct backing){.iface = {&backing_vtbl}, .max = size};
    atomic_init(&buffer->refs, 1);
    *out = &buffer->iface;
    ++allocations;
    ++live_buffers;
    return S_OK;
}

static const struct wg_format nv12 = {WG_MAJOR_TYPE_VIDEO, {.video = {3840, 2160, WG_VIDEO_FORMAT_NV12}}};
static const struct wg_format bgra = {WG_MAJOR_TYPE_VIDEO, {.video = {3840, -2160, WG_VIDEO_FORMAT_BGRA}}};

static void balanced(void)
{
    CHECK(!heap_live && !live_buffers && allocations == releases);
}

static IMFMediaBuffer *take(struct mf_pool *pool, DWORD size)
{
    IMFMediaBuffer *buffer = NULL;
    CHECK(mf_pool_get(pool, size, &buffer) == S_OK && buffer);
    return buffer;
}

static BYTE pixel(DWORD offset, unsigned int seed)
{
    return (BYTE)(offset * 37u + (offset >> 8) + seed * 29u);
}

static void write_frame(IMFMediaBuffer *buffer, DWORD size, unsigned int seed)
{
    BYTE *bytes;
    DWORD max, length;
    CHECK(IMFMediaBuffer_Lock(buffer, &bytes, &max, &length) == S_OK && max == size && !length);
    for (DWORD i = 0; i < size; ++i) bytes[i] = pixel(i, seed);
    CHECK(IMFMediaBuffer_Unlock(buffer) == S_OK);
    CHECK(IMFMediaBuffer_SetCurrentLength(buffer, size) == S_OK);
}

static void check_frame(IMFMediaBuffer *buffer, DWORD size, unsigned int seed)
{
    BYTE *bytes;
    DWORD length;
    CHECK(IMFMediaBuffer_GetCurrentLength(buffer, &length) == S_OK && length == size);
    CHECK(IMFMediaBuffer_Lock(buffer, &bytes, NULL, NULL) == S_OK);
    for (DWORD i = 0; i < size; ++i) CHECK(bytes[i] == pixel(i, seed));
    CHECK(IMFMediaBuffer_Unlock(buffer) == S_OK);
}

static void eligibility(void)
{
    const WCHAR *settings[] = {NULL, L"", L"0", L"01", L"11", L" 1"};
    for (size_t i = 0; i < ARRAY_SIZE(settings); ++i) {
        environment = settings[i];
        SetLastError(1234);
        CHECK(!mf_pool_create(&nv12) && GetLastError() == 1234);
    }
    environment = L"1";

    WCHAR long_path[MAX_PATH + 1];
    wmemset(long_path, L'a', MAX_PATH);
    long_path[MAX_PATH] = L'\0';
    const WCHAR *modules[] = {NULL, L"C:\\tests\\unrelated.exe", L"MF4KProbe.exe-extra", long_path};
    for (size_t i = 0; i < ARRAY_SIZE(modules); ++i) {
        module_name = modules[i];
        CHECK(!mf_pool_create(&nv12) && GetLastError() == 1234);
    }
    module_name = L"C:/tests/sub/mf4KpRoBe.EXE";

    struct wg_format wrong = nv12;
    wrong.major_type = WG_MAJOR_TYPE_AUDIO;
    CHECK(!mf_pool_create(NULL) && !mf_pool_create(&wrong));
    wrong = nv12;
    wrong.u.video.width = 1920;
    CHECK(!mf_pool_create(&wrong));
    wrong = nv12;
    wrong.u.video.height = 1080;
    CHECK(!mf_pool_create(&wrong));
    wrong = nv12;
    wrong.u.video.format = WG_VIDEO_FORMAT_I420;
    CHECK(!mf_pool_create(&wrong));

    struct mf_pool *pool = mf_pool_create(&nv12);
    CHECK(pool && GetLastError() == 1234);
    const DWORD sizes[] = {0, pool->length - 1, pool->length + 1};
    for (size_t i = 0; i < ARRAY_SIZE(sizes); ++i) {
        IMFMediaBuffer *raw = take(pool, sizes[i]);
        DWORD got;
        CHECK(raw->lpVtbl == &backing_vtbl && IMFMediaBuffer_GetMaxLength(raw, &got) == S_OK && got == sizes[i]);
        IMFMediaBuffer_Release(raw);
    }
    CHECK(!pool->idle && !pool->hits && !pool->misses);
    mf_pool_close(&pool);
    CHECK(!pool && GetLastError() == 1234);
    mf_pool_close(&pool);
    balanced();
}

static void frames_and_references(const struct wg_format *format, DWORD size)
{
    struct mf_pool *pool = mf_pool_create(format);
    CHECK(pool && pool->length == size);
    unsigned int start = allocations;
    IMFMediaBuffer *first = take(pool, size);
    CHECK(first->lpVtbl != &backing_vtbl);
    DWORD max;
    CHECK(IMFMediaBuffer_GetMaxLength(first, &max) == S_OK && max == size);
    CHECK(IMFMediaBuffer_SetCurrentLength(first, size + 1) == E_INVALIDARG);
    CHECK(IMFMediaBuffer_QueryInterface(first, &IID_IUnknown, NULL) == E_POINTER);
    const IID *unsupported[] = {&IID_IMF2DBuffer, &IID_IMF2DBuffer2, &IID_IMFDXGIBuffer};
    for (size_t i = 0; i < ARRAY_SIZE(unsupported); ++i) {
        void *out = first;
        CHECK(IMFMediaBuffer_QueryInterface(first, unsupported[i], &out) == E_NOINTERFACE && !out);
    }

    void *ref, *second_interface;
    CHECK(IMFMediaBuffer_QueryInterface(first, &IID_IUnknown, &ref) == S_OK && ref == first);
    CHECK(IMFMediaBuffer_QueryInterface(first, &IID_IMFMediaBuffer, &second_interface) == S_OK && second_interface == first);
    CHECK(IMFMediaBuffer_Release((IMFMediaBuffer *)second_interface) == 2);
    write_frame(first, size, 1);
    CHECK(IMFMediaBuffer_Release(first) == 1 && !pool->idle);
    IMFMediaBuffer *other = take(pool, size);
    write_frame(other, size, 2);
    check_frame(ref, size, 1);
    check_frame(other, size, 2);
    CHECK(allocations == start + 2 && pool->misses == 2 && !pool->hits);
    CHECK(IMFMediaBuffer_Release(other) == 0 && pool->idle);
    CHECK(IMFMediaBuffer_Release((IMFMediaBuffer *)ref) == 0 && pool->evict == 1 && live_buffers == 1);

    IMFMediaBuffer *next = take(pool, size);
    CHECK(allocations == start + 2 && pool->hits == 1);
    write_frame(next, size, 3);
    check_frame(next, size, 3);
    IMFMediaBuffer_Release(next);
    mf_pool_close(&pool);
    balanced();
}

static void failed_operations(void)
{
    fail_calloc = true;
    struct mf_pool *pool = mf_pool_create(&nv12);
    CHECK(!pool);
    IMFMediaBuffer *raw = take(NULL, 32);
    CHECK(raw->lpVtbl == &backing_vtbl);
    IMFMediaBuffer_Release(raw);

    pool = mf_pool_create(&nv12);
    CHECK(pool);
    DWORD size = pool->length;
    IMFMediaBuffer *buffer = take(pool, size);
    CHECK(IMFMediaBuffer_SetCurrentLength(buffer, size) == S_OK);
    IMFMediaBuffer_Release(buffer);

    unsigned int allocated_before = allocations, evicted_before = releases;
    fail_calloc = true;
    raw = take(pool, size);
    CHECK(raw->lpVtbl == &backing_vtbl && pool->idle && !pool->hits && pool->misses == 1);
    IMFMediaBuffer_Release(raw);
    CHECK(allocations == allocated_before + 1 && releases == evicted_before + 1);

    fail_reset = true;
    fail_create = true;
    IMFMediaBuffer *out = &((IMFMediaBuffer){&backing_vtbl});
    CHECK(mf_pool_get(pool, size, &out) == E_OUTOFMEMORY && !out);
    CHECK(!pool->idle && pool->evict == 1 && pool->misses == 2 && !live_buffers && heap_live == 1);

    buffer = take(pool, size);
    CHECK(IMFMediaBuffer_SetCurrentLength(buffer, 9) == S_OK);
    IMFMediaBuffer_Release(buffer);
    fail_reset = true;
    unsigned int old_releases = releases;
    buffer = take(pool, size);
    CHECK(releases == old_releases + 1 && pool->evict == 2 && pool->misses == 4);
    DWORD length;
    CHECK(IMFMediaBuffer_GetCurrentLength(buffer, &length) == S_OK && !length);

    BYTE *bytes = NULL;
    fail_lock = true;
    CHECK(IMFMediaBuffer_Lock(buffer, &bytes, NULL, NULL) == E_FAIL && !bytes);
    /* The caller aborts publishing this sample and releases its reference. */
    IMFMediaBuffer_Release(buffer);
    buffer = take(pool, size);
    CHECK(pool->hits == 1);
    IMFMediaBuffer_Release(buffer);
    mf_pool_close(&pool);
    balanced();
}

static void seek_with_late_release(void)
{
    struct mf_pool *old = mf_pool_create(&nv12);
    CHECK(old);
    DWORD size = old->length;
    IMFMediaBuffer *borrowed = take(old, size);
    write_frame(borrowed, size, 4);
    IMFMediaBuffer *idle = take(old, size);
    IMFMediaBuffer_Release(idle);
    CHECK(old->idle && live_buffers == 2);

    mf_pool_close(&old);
    CHECK(!old && live_buffers == 1 && heap_live == 2);
    /* Seek/reset creates a new pool while a consumer still owns the old frame. */
    struct mf_pool *next = mf_pool_create(&nv12);
    CHECK(next);
    IMFMediaBuffer *fresh = take(next, size);
    write_frame(fresh, size, 5);
    check_frame(borrowed, size, 4);
    unsigned int before = releases;
    IMFMediaBuffer_Release(borrowed);
    CHECK(releases == before + 1 && !next->idle && next->misses == 1);
    check_frame(fresh, size, 5);
    IMFMediaBuffer_Release(fresh);
    mf_pool_close(&next);
    balanced();
}

struct release_job { pthread_barrier_t *barrier; IMFMediaBuffer *buffer; };

static void wait_for_workers(pthread_barrier_t *barrier)
{
    int result = pthread_barrier_wait(barrier);
    CHECK(result == 0 || result == PTHREAD_BARRIER_SERIAL_THREAD);
}

static void *release_worker(void *data)
{
    struct release_job *job = data;
    wait_for_workers(job->barrier);
    IMFMediaBuffer_Release(job->buffer);
    return NULL;
}

static void concurrent_returns(bool close_during_return, bool single_proxy)
{
    enum { WORKERS = 5 };
    pthread_t threads[WORKERS];
    struct release_job jobs[WORKERS];
    pthread_barrier_t barrier;
    struct mf_pool *pool = mf_pool_create(&nv12);
    CHECK(pool && !pthread_barrier_init(&barrier, NULL, WORKERS + 1));
    DWORD size = pool->length;
    for (unsigned int i = 0; i < WORKERS; ++i) {
        jobs[i].barrier = &barrier;
        jobs[i].buffer = single_proxy && i ? jobs[0].buffer : take(pool, size);
        if (single_proxy && i) CHECK(IMFMediaBuffer_AddRef(jobs[i].buffer) == i + 1);
        CHECK(!pthread_create(&threads[i], NULL, release_worker, &jobs[i]));
    }
    CHECK(live_buffers == (single_proxy ? 1 : WORKERS));
    wait_for_workers(&barrier);
    if (close_during_return) mf_pool_close(&pool);
    for (unsigned int i = 0; i < WORKERS; ++i) CHECK(!pthread_join(threads[i], NULL));
    CHECK(!pthread_barrier_destroy(&barrier));

    if (!close_during_return) {
        CHECK(pool->idle && live_buffers == 1 && heap_live == 1);
        CHECK(pool->misses == (single_proxy ? 1 : WORKERS) && pool->evict == (single_proxy ? 0 : WORKERS - 1));
        unsigned int start = allocations;
        IMFMediaBuffer *again = take(pool, size);
        CHECK(allocations == start && pool->hits == 1);
        IMFMediaBuffer_Release(again);
        mf_pool_close(&pool);
    }
    CHECK(!pool);
    balanced();
}

int main(void)
{
    eligibility();
    frames_and_references(&nv12, 3840 * 2160 * 3 / 2);
    frames_and_references(&bgra, 3840 * 2160 * 4);
    failed_operations();
    seek_with_late_release();
    concurrent_returns(false, false);
    concurrent_returns(false, true);
    for (unsigned int i = 0; i < 16; ++i) concurrent_returns(true, i % 2);
    CHECK(reports && create_calls > allocations);
    printf("MF single-slot host checks passed (%u backing allocations, %u releases)\n", allocations, releases);
    return 0;
}
