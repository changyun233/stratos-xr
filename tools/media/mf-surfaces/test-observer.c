/* Test the exact observer with synthetic plain/COM-like buffers. No decoder, loader, or GPU. */
#include <assert.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
typedef int BOOL, HRESULT, GUID;
typedef unsigned int DWORD;
typedef unsigned long long UINT64;
typedef wchar_t WCHAR;
typedef pthread_mutex_t SRWLOCK;
typedef pthread_once_t INIT_ONCE;
#define SRWLOCK_INIT PTHREAD_MUTEX_INITIALIZER
#define INIT_ONCE_STATIC_INIT PTHREAD_ONCE_INIT
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define TRUE 1
#define CALLBACK
#define FAILED(hr) ((hr) < 0)
#define SUCCEEDED(hr) ((hr) >= 0)
#define E_NOINTERFACE (-2)
#define D3D11_USAGE_DEFAULT 0
#define DXGI_FORMAT_B8G8R8A8_UNORM 87
#define D3D11_BIND_RENDER_TARGET 32
static const GUID IID_IMFDXGIBuffer = 1, IID_IMF2DBuffer2 = 2, IID_ID3D11Texture2D = 3,
                  MFVideoFormat_NV12 = 4, MFVideoFormat_RGB32 = 5, MFVideoFormat_ARGB32 = 6,
                  MF_MT_FRAME_SIZE = 7, MF_MT_SUBTYPE = 8;
#define IsEqualGUID(a, b) (*(a) == *(b))
typedef struct {
    unsigned Width, Height, MipLevels, ArraySize;
    struct {
        unsigned Count;
    } SampleDesc;
    int Usage, Format, BindFlags;
} D3D11_TEXTURE2D_DESC;
typedef struct buffer {
    int balance, dxgi, plane, texture;
    D3D11_TEXTURE2D_DESC desc;
} IMFMediaBuffer;
typedef IMFMediaBuffer IMF2DBuffer2, IMFDXGIBuffer, ID3D11Texture2D;
typedef struct {
    DWORD count;
    IMFMediaBuffer *buf;
} IMFSample;
typedef struct {
    UINT64 size;
    GUID format;
} IMFMediaType;
enum wg_surface_stage {
    wg_decoder_out,
    wg_color_push,
    wg_color_read,
    wg_vp_push,
    wg_vp_read,
    wg_vp_d3d_in,
    wg_vp_d3d_out
};
static _Thread_local DWORD last_error;
static unsigned reports, queries;
static char last_report[512];
static const char *setting;
static DWORD GetLastError(void)
{
    return last_error;
}
static void SetLastError(DWORD e)
{
    last_error = e;
}
static DWORD GetEnvironmentVariableW(const WCHAR *key, WCHAR *buf, DWORD n)
{
    assert(!wcscmp(key, L"STRATOS_MF_SURFACE_STATS") && n == 2);
    size_t len = strlen(setting);
    last_error = 8;
    if (len >= n)
        return (DWORD)(len + 1);
    buf[0] = (WCHAR)setting[0];
    buf[len] = 0;
    return (DWORD)len;
}
static BOOL (*init_fun)(INIT_ONCE *, void *, void **);
static void init_wrapper(void)
{
    init_fun(NULL, NULL, NULL);
}
static void InitOnceExecuteOnce(INIT_ONCE *once, BOOL (*fn)(INIT_ONCE *, void *, void **), void *user,
                                void **result)
{
    assert(!user && !result);
    /* First observer is invoked on the main thread before parallel test. */
    if (!init_fun)
        init_fun = fn;
    pthread_once(once, init_wrapper);
}
#define AcquireSRWLockExclusive pthread_mutex_lock
#define ReleaseSRWLockExclusive pthread_mutex_unlock
static void WINE_MESSAGE(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(last_report, sizeof(last_report), fmt, ap);
    va_end(ap);
    reports++;
}
static int IMFMediaType_GetUINT64(IMFMediaType *t, const GUID *key, UINT64 *v)
{
    assert(*key == 7);
    *v = t->size;
    return 0;
}
static int IMFMediaType_GetGUID(IMFMediaType *t, const GUID *key, GUID *v)
{
    assert(*key == 8);
    *v = t->format;
    return 0;
}
static int IMFSample_GetBufferCount(IMFSample *s, DWORD *n)
{
    ++queries;
    *n = s->count;
    return 0;
}
static int IMFSample_GetBufferByIndex(IMFSample *s, DWORD i, IMFMediaBuffer **p)
{
    assert(!i);
    *p = s->buf;
    if (!*p)
        return -1;
    ++(*p)->balance;
    return 0;
}
static int IMFMediaBuffer_QueryInterface(IMFMediaBuffer *b, const GUID *id, void **out)
{
    int hr = *id == IID_IMFDXGIBuffer ? b->dxgi : b->plane;
    if (!hr) {
        ++b->balance;
        *out = b;
    }
    return hr;
}
static int IMFDXGIBuffer_GetResource(IMFDXGIBuffer *b, const GUID *id, void **out)
{
    assert(*id == IID_ID3D11Texture2D);
    if (!b->texture) {
        return -1;
    }
    ++b->balance;
    *out = b;
    return 0;
}
static void ID3D11Texture2D_GetDesc(ID3D11Texture2D *b, D3D11_TEXTURE2D_DESC *d)
{
    *d = b->desc;
}
static void release(IMFMediaBuffer *b)
{
    assert(b->balance > 0);
    --b->balance;
}
#define IMFMediaBuffer_Release release
#define IMFDXGIBuffer_Release release
#define IMF2DBuffer2_Release release
#define ID3D11Texture2D_Release release
#include "surface_stats.h"

static void *worker(void *data)
{
    IMFMediaType *type = data;
    /* NULL sample exercises only lock/counter update with thread-local last_error. */
    for (int i = 0; i < 1000; i++)
        wg_observe_surface(wg_color_read, type, NULL);
    return NULL;
}
int main(int argc, char **argv)
{
    assert(argc == 2);
    setting = argv[1];
    IMFMediaType t = {((UINT64)3840 << 32) | 2160, MFVideoFormat_NV12};
    IMFMediaBuffer b = {.dxgi = E_NOINTERFACE,
                        .texture = 1,
                        .desc = {3840,
                                 2160,
                                 1,
                                 1,
                                 {1},
                                 D3D11_USAGE_DEFAULT,
                                 DXGI_FORMAT_B8G8R8A8_UNORM,
                                 D3D11_BIND_RENDER_TARGET}};
    IMFSample s = {1, &b};
    last_error = 91;
    wg_observe_surface(wg_vp_push, &t, &s);
    assert(last_error == 91 && !b.balance);
    if (strcmp(setting, "1")) {
        flush_surface_stats();
        assert(!reports && !queries && last_error == 91);
        return 0;
    }
    assert(reports == 1 && queries == 1 &&
           strstr(last_report, "stage=vp_wg_push format=nv12 n=1 no_dxgi=1"));
    t.size--;
    wg_observe_surface(wg_vp_push, &t, &s);
    t.size++;
    t.format = -1;
    wg_observe_surface(wg_vp_push, &t, &s);
    t.format = MFVideoFormat_NV12;
    assert(queries == 1);
    b.dxgi = 0;
    wg_observe_surface(wg_vp_push, &t, &s);
    assert(!b.balance);
    b.desc.ArraySize = 2;
    wg_observe_surface(wg_vp_push, &t, &s);
    assert(!b.balance);
    b.plane = E_NOINTERFACE;
    wg_observe_surface(wg_vp_push, &t, &s);
    assert(!b.balance);
    s.count = 2;
    wg_observe_surface(wg_vp_push, &t, &s);
    s.count = 1;
    b.dxgi = -3;
    wg_observe_surface(wg_vp_push, &t, &s);
    assert(!b.balance);
    flush_surface_stats();
    assert(reports == 2 && last_error == 91);
    assert(!strcmp(last_report, "stratos-mf-surfaces v=1 stage=vp_wg_push format=nv12 n=6 no_dxgi=1 "
                                "dxgi_rtv=1 dxgi_other=1 dxgi_no_2d=1 multiple=1 unknown=1\n"));
    flush_surface_stats();
    assert(reports == 2);
    t.format = MFVideoFormat_RGB32;
    pthread_t threads[4];
    for (int i = 0; i < 4; i++)
        assert(!pthread_create(&threads[i], NULL, worker, &t));
    for (int i = 0; i < 4; i++)
        assert(!pthread_join(threads[i], NULL));
    flush_surface_stats();
    assert(surface_counts[wg_color_read][1].n == 4000);
    assert(surface_counts[wg_color_read][1].counts[unknown] == 4000);
    assert(strstr(last_report, "stage=color_read format=rgb32 n=4000 "));
    assert(last_error == 91);
    return 0;
}
