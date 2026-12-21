// Run as a regular x64 Windows guest. Load graphics DLLs after opening the
// report so a missing DLL and a failure before the entry point look different.
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#define INITGUID
#include <windows.h>
#include <dxgi1_4.h>
#include <d3d12.h>

static HANDLE report;

static void line(const char *text)
{
    DWORD written;
    WriteFile(report, text, lstrlenA(text), &written, NULL);
    WriteFile(report, "\n", 1, &written, NULL);
    FlushFileBuffers(report);
}

static void check(const char *stage, HRESULT result)
{
    char buf[128];
    wsprintfA(buf, "%s=0x%08X", stage, (unsigned)result);
    line(buf);
    if (FAILED(result))
        ExitProcess(1);
}

static FARPROC load(const char *dll, const char *entry)
{
    HMODULE mod = LoadLibraryA(dll);
    if (!mod)
        check(dll, HRESULT_FROM_WIN32(GetLastError()));
    FARPROC proc = GetProcAddress(mod, entry);
    if (!proc)
        check(entry, HRESULT_FROM_WIN32(GetLastError()));
    return proc;
}

#ifdef TEST_SM67
#include "probe-sm67.h"
#define REPORT_FILE "sm67.txt"
#else
#define REPORT_FILE "probe.txt"
#endif

void mainCRTStartup(void)
{
    report = CreateFileA("C:\\stratos-xr\\" REPORT_FILE, GENERIC_WRITE, FILE_SHARE_READ,
                         NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (report == INVALID_HANDLE_VALUE)
        ExitProcess(2);
    line("x64=started");

    IDXGIFactory1 *factory;
    IDXGIAdapter1 *adapter;
    DXGI_ADAPTER_DESC1 desc;
    HRESULT (WINAPI *make_factory)(REFIID, void **) = (void *)load("dxgi.dll", "CreateDXGIFactory1");
    check("CreateDXGIFactory1", make_factory(&IID_IDXGIFactory1, (void **)&factory));
    check("EnumAdapters1", IDXGIFactory1_EnumAdapters1(factory, 0, &adapter));
    check("GetDesc1", IDXGIAdapter1_GetDesc1(adapter, &desc));
    char buf[512];
    if (WideCharToMultiByte(CP_UTF8, 0, desc.Description, -1, buf, sizeof(buf), NULL, NULL))
        line(buf);
    wsprintfA(buf, "dedicatedMiB=%u sharedMiB=%u", (unsigned)(desc.DedicatedVideoMemory >> 20),
              (unsigned)(desc.SharedSystemMemory >> 20));
    line(buf);
    BOOL budget = desc.DedicatedVideoMemory && desc.SharedSystemMemory &&
                  desc.DedicatedVideoMemory <= (4096ull << 20) &&
                  desc.SharedSystemMemory <= (5120ull << 20);
    line(budget ? "budget=ok" : "budget=failed");
    if (desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE)
        check("software_adapter", E_FAIL);

    ID3D12Device *device;
    PFN_D3D12_CREATE_DEVICE make_device = (void *)load("d3d12.dll", "D3D12CreateDevice");
    check("D3D12CreateDevice_12_0", make_device((IUnknown *)adapter, D3D_FEATURE_LEVEL_12_0,
                                               &IID_ID3D12Device, (void **)&device));
    D3D12_FEATURE_DATA_D3D12_OPTIONS options = {0};
    check("CheckFeatureSupport_Options", ID3D12Device_CheckFeatureSupport(device,
          D3D12_FEATURE_D3D12_OPTIONS, &options, sizeof(options)));
    line(options.ROVsSupported ? "rasterizerOrderedViews=1" : "rasterizerOrderedViews=0");
    D3D12_FEATURE_DATA_SHADER_MODEL sm = {D3D_SHADER_MODEL_6_7};
    if (SUCCEEDED(ID3D12Device_CheckFeatureSupport(device, D3D12_FEATURE_SHADER_MODEL, &sm, sizeof(sm)))) {
        wsprintfA(buf, "shaderModelUpTo6_7=0x%X", sm.HighestShaderModel);
        line(buf);
    }

    D3D12_COMMAND_QUEUE_DESC qdesc = {.Type = D3D12_COMMAND_LIST_TYPE_DIRECT};
    ID3D12CommandQueue *queue;
    ID3D12Fence *fence;
    check("CreateCommandQueue", ID3D12Device_CreateCommandQueue(device, &qdesc,
                                        &IID_ID3D12CommandQueue, (void **)&queue));
    check("CreateFence", ID3D12Device_CreateFence(device, 0, D3D12_FENCE_FLAG_NONE,
                                                  &IID_ID3D12Fence, (void **)&fence));
    HANDLE event = CreateEventA(NULL, FALSE, FALSE, NULL);
    if (!event)
        check("CreateEvent", HRESULT_FROM_WIN32(GetLastError()));
    check("SetEventOnCompletion", ID3D12Fence_SetEventOnCompletion(fence, 1, event));
    check("Signal", ID3D12CommandQueue_Signal(queue, fence, 1));
    if (WaitForSingleObject(event, 10000) != WAIT_OBJECT_0 || ID3D12Fence_GetCompletedValue(fence) != 1)
        check("fence_incomplete", E_FAIL);
#ifdef TEST_SM67
    if (sm.HighestShaderModel < D3D_SHADER_MODEL_6_7)
        check("missingSM67", E_FAIL);
    test_quad_vote(device, queue, fence, event);
#endif
    check("GetDeviceRemovedReason", ID3D12Device_GetDeviceRemovedReason(device));
    CloseHandle(event);
    ID3D12Fence_Release(fence);
    ID3D12CommandQueue_Release(queue);
    ID3D12Device_Release(device);
    IDXGIAdapter1_Release(adapter);
    IDXGIFactory1_Release(factory);
    line(budget ? "result=pass" : "result=fail");
    CloseHandle(report);
    ExitProcess(budget ? 0 : 1);
}
