/* Host equivalents for the Windows calls made by the production pool header. */
#pragma once

#include <pthread.h>
#include <sched.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

typedef int BOOL;
typedef uint8_t BYTE;
typedef uint32_t DWORD, ULONG;
typedef int32_t HRESULT, LONG;
typedef wchar_t WCHAR;
typedef struct { unsigned int id; } IID;
typedef const IID *REFIID;
typedef struct IMFMediaBuffer IMFMediaBuffer;

#define WINAPI
#define TRUE 1
#define FALSE 0
#define MAX_PATH 260
#define S_OK ((HRESULT)0)
#define E_FAIL ((HRESULT)0x80004005)
#define E_NOINTERFACE ((HRESULT)0x80004002)
#define E_POINTER ((HRESULT)0x80004003)
#define E_OUTOFMEMORY ((HRESULT)0x8007000e)
#define E_INVALIDARG ((HRESULT)0x80070057)
#define SUCCEEDED(hr) ((HRESULT)(hr) >= 0)
#define FAILED(hr) ((HRESULT)(hr) < 0)
#define ARRAY_SIZE(a) (sizeof(a) / sizeof(*(a)))
#define CONTAINING_RECORD(p, type, field) ((type *)((char *)(p) - offsetof(type, field)))
#define wcsicmp wcscasecmp

static const IID IID_IUnknown = {1}, IID_IMFMediaBuffer = {2};
static const IID IID_IMF2DBuffer = {3}, IID_IMF2DBuffer2 = {4}, IID_IMFDXGIBuffer = {5};
static inline BOOL IsEqualIID(REFIID a, REFIID b) { return a->id == b->id; }

typedef struct IMFMediaBufferVtbl {
    HRESULT (*QueryInterface)(IMFMediaBuffer *, REFIID, void **);
    ULONG (*AddRef)(IMFMediaBuffer *);
    ULONG (*Release)(IMFMediaBuffer *);
    HRESULT (*Lock)(IMFMediaBuffer *, BYTE **, DWORD *, DWORD *);
    HRESULT (*Unlock)(IMFMediaBuffer *);
    HRESULT (*GetCurrentLength)(IMFMediaBuffer *, DWORD *);
    HRESULT (*SetCurrentLength)(IMFMediaBuffer *, DWORD);
    HRESULT (*GetMaxLength)(IMFMediaBuffer *, DWORD *);
} IMFMediaBufferVtbl;
struct IMFMediaBuffer { const IMFMediaBufferVtbl *lpVtbl; };

#define IMFMediaBuffer_QueryInterface(obj, iid, out) ((obj)->lpVtbl->QueryInterface((obj), (iid), (out)))
#define IMFMediaBuffer_AddRef(obj) ((obj)->lpVtbl->AddRef((obj)))
#define IMFMediaBuffer_Release(obj) ((obj)->lpVtbl->Release((obj)))
#define IMFMediaBuffer_Lock(obj, bytes, max, length) ((obj)->lpVtbl->Lock((obj), (bytes), (max), (length)))
#define IMFMediaBuffer_Unlock(obj) ((obj)->lpVtbl->Unlock((obj)))
#define IMFMediaBuffer_GetCurrentLength(obj, out) ((obj)->lpVtbl->GetCurrentLength((obj), (out)))
#define IMFMediaBuffer_SetCurrentLength(obj, length) ((obj)->lpVtbl->SetCurrentLength((obj), (length)))
#define IMFMediaBuffer_GetMaxLength(obj, out) ((obj)->lpVtbl->GetMaxLength((obj), (out)))

typedef atomic_bool SRWLOCK;
static _Thread_local unsigned int fixture_locks;
static inline void InitializeSRWLock(SRWLOCK *lock) { atomic_init(lock, false); }
static inline void AcquireSRWLockExclusive(SRWLOCK *lock)
{
    while (atomic_exchange_explicit(lock, true, memory_order_acquire)) sched_yield();
    ++fixture_locks;
}
static inline void ReleaseSRWLockExclusive(SRWLOCK *lock)
{
    --fixture_locks;
    atomic_store_explicit(lock, false, memory_order_release);
}
static inline LONG InterlockedIncrement(LONG volatile *value) { return __atomic_add_fetch(value, 1, __ATOMIC_SEQ_CST); }
static inline LONG InterlockedDecrement(LONG volatile *value) { return __atomic_sub_fetch(value, 1, __ATOMIC_SEQ_CST); }

enum { WG_MAJOR_TYPE_VIDEO = 1, WG_MAJOR_TYPE_AUDIO = 2 };
enum { WG_VIDEO_FORMAT_NV12 = 1, WG_VIDEO_FORMAT_BGRA = 2, WG_VIDEO_FORMAT_I420 = 3 };
struct wg_format {
    int major_type;
    union { struct { unsigned int width; int height; int format; } video; } u;
};

static DWORD GetEnvironmentVariableW(const WCHAR *, WCHAR *, DWORD);
static DWORD GetModuleFileNameW(void *, WCHAR *, DWORD);
static DWORD GetLastError(void);
static void SetLastError(DWORD);
static HRESULT MFCreateMemoryBuffer(DWORD, IMFMediaBuffer **);
static void *fixture_calloc(size_t, size_t);
static void fixture_free(void *);
static void fixture_message(const char *, ...);
#define WINE_MESSAGE fixture_message
