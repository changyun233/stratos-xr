// OpenXR loader/runtime forwarding for one active WinlatorXR session.
// No D3D hooks, frame contents, poses, input values or account data.
#define WIN32_LEAN_AND_MEAN
#define XR_NO_PROTOTYPES
#include <windows.h>
#include <openxr/openxr_loader_negotiation.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdatomic.h>

#define BASE "C:\\stratos-xr\\vr\\"
#define COUNT 1024
static INIT_ONCE init = INIT_ONCE_STATIC_INIT;
static PFN_xrNegotiateLoaderRuntimeInterface negotiate;
static _Atomic(PFN_xrGetInstanceProcAddr) get_proc;
static _Atomic(PFN_xrEndFrame) end_frame;
static _Atomic(PFN_xrBeginSession) begin_session;
static SRWLOCK lock = SRWLOCK_INIT;
static const char *path;
static struct {
    XrSession session;
    LARGE_INTEGER last, frequency;
    double intervals[COUNT], sum, submit;
    unsigned n, total, slow;
} meter;

static BOOL CALLBACK initialize(PINIT_ONCE once, PVOID param, PVOID *context)
{
    (void)once;
    (void)param;
    (void)context;
    HMODULE real = LoadLibraryW(L"C:\\stratos-xr\\vr\\openxr_wxr.dll");
    if (!real) return FALSE;
    negotiate = (PFN_xrNegotiateLoaderRuntimeInterface)GetProcAddress(real, "xrNegotiateLoaderRuntimeInterface");
    if (!negotiate) {
        FreeLibrary(real);
        return FALSE;
    }
    char module[MAX_PATH];
    DWORD len = GetModuleFileNameA(NULL, module, sizeof(module));
    if (len && len < sizeof(module)) {
        char *name = strrchr(module, '\\');
        if (name && !lstrcmpiA(name + 1, "hello_xr.exe")) path = BASE "sample.frames";
        if (name && !lstrcmpiA(name + 1, "FlightSimulator2024.exe")) path = BASE "game.frames";
    }
    return TRUE;
}

static int compare(const void *a, const void *b)
{
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

static XrResult XRAPI_CALL begin(XrSession s, const XrSessionBeginInfo *info)
{
    XrResult result = begin_session(s, info);
    if (result != XR_SUCCESS) return result;
    AcquireSRWLockExclusive(&lock);
    memset(&meter, 0, sizeof(meter));
    meter.session = s;
    QueryPerformanceFrequency(&meter.frequency);
    FILE *f = fopen(path, "w");
    if (f) {
        fprintf(f, "begin viewConfig=%d\n", (int)info->primaryViewConfigurationType);
        fclose(f);
    }
    ReleaseSRWLockExclusive(&lock);
    return result;
}

static void record(XrSession s, LARGE_INTEGER start, LARGE_INTEGER now)
{
    if (s != meter.session || !meter.frequency.QuadPart) return;
    LARGE_INTEGER prev = meter.last;
    meter.last = now;
    // Count only intervals between successful projection submissions.
    if (!prev.QuadPart) return;
    const double ms = 1000.0 / meter.frequency.QuadPart;
    double dt = (now.QuadPart - prev.QuadPart) * ms;
    meter.intervals[meter.n++] = dt;
    meter.total++;
    meter.sum += dt;
    meter.submit += (now.QuadPart - start.QuadPart) * ms;
    meter.slow += dt > 1000.0 / 36;
    if (meter.sum < 5000.0 && meter.n < COUNT) return;
    unsigned n = meter.n;
    qsort(meter.intervals, n, sizeof(double), compare);
    FILE *f = fopen(path, "a");
    if (f) {
        fprintf(f, "total=%u n=%u ms=%.2f fps=%.2f p50=%.2f p95=%.2f p99=%.2f endMean=%.2f over36=%u\n",
                meter.total, n, meter.sum, n * 1000.0 / meter.sum,
                meter.intervals[(n * 50 + 99) / 100 - 1], meter.intervals[(n * 95 + 99) / 100 - 1],
                meter.intervals[(n * 99 + 99) / 100 - 1], meter.submit / n, meter.slow);
        fclose(f);
    }
    meter.n = meter.slow = 0;
    meter.submit = meter.sum = 0;
}

static XrResult XRAPI_CALL end(XrSession s, const XrFrameEndInfo *info)
{
    LARGE_INTEGER start, now;
    QueryPerformanceCounter(&start);
    XrResult result = end_frame(s, info);
    QueryPerformanceCounter(&now);
    if (result != XR_SUCCESS || !info || !info->layers) return result;
    for (uint32_t i = 0; i < info->layerCount; ++i) {
        const XrCompositionLayerBaseHeader *layer = info->layers[i];
        if (!layer || layer->type != XR_TYPE_COMPOSITION_LAYER_PROJECTION) continue;
        if (((const XrCompositionLayerProjection *)layer)->viewCount < 2) continue;
        AcquireSRWLockExclusive(&lock);
        record(s, start, now);
        ReleaseSRWLockExclusive(&lock);
        break;
    }
    return result;
}

static XrResult XRAPI_CALL resolve(XrInstance instance, const char *name, PFN_xrVoidFunction *fn)
{
    XrResult result = get_proc(instance, name, fn);
    if (result != XR_SUCCESS || !fn || !*fn || !path) return result;
    if (!strcmp(name, "xrGetInstanceProcAddr")) {
        *fn = (PFN_xrVoidFunction)resolve;
    } else if (!strcmp(name, "xrBeginSession")) {
        begin_session = (PFN_xrBeginSession)*fn;
        *fn = (PFN_xrVoidFunction)begin;
    } else if (!strcmp(name, "xrEndFrame")) {
        end_frame = (PFN_xrEndFrame)*fn;
        *fn = (PFN_xrVoidFunction)end;
    }
    return result;
}

__declspec(dllexport) XrResult XRAPI_CALL xrNegotiateLoaderRuntimeInterface(
    const XrNegotiateLoaderInfo *loader, XrNegotiateRuntimeRequest *runtime)
{
    if (!InitOnceExecuteOnce(&init, initialize, NULL, NULL)) return XR_ERROR_INITIALIZATION_FAILED;
    XrResult result = negotiate(loader, runtime);
    if (result == XR_SUCCESS && runtime->getInstanceProcAddr && path) {
        get_proc = runtime->getInstanceProcAddr;
        runtime->getInstanceProcAddr = resolve;
    }
    return result;
}
