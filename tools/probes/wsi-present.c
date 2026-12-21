/* Isolated D3D12 flip-model test; all buffers belong to this process. */
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#define INITGUID
#include <windows.h>
#include <dxgi1_4.h>
#include <d3d12.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { WIDTH = 1920, HEIGHT = 1080, MAX_BUFFERS = 4, GPU_TIMEOUT_MS = 10000 };

struct frame {
    ID3D12Resource *image;
    ID3D12CommandAllocator *allocator;
    ID3D12GraphicsCommandList *list;
    D3D12_CPU_DESCRIPTOR_HANDLE rtv;
    UINT64 fence_value;
};
struct probe {
    HWND window;
    ID3D12Device *device;
    ID3D12CommandQueue *queue;
    ID3D12Fence *fence;
    HANDLE event;
    IDXGIFactory2 *factory;
    IDXGISwapChain1 *chain1;
    IDXGISwapChain3 *chain;
    ID3D12DescriptorHeap *heap;
    struct frame frames[MAX_BUFFERS];
    UINT sync, count;
    UINT64 serial;
    LARGE_INTEGER frequency;
    unsigned int allocator_waits;
    UINT64 allocator_wait_ticks;
};

static HRESULT checked(HRESULT hr, const char *operation)
{
    if (FAILED(hr))
        fprintf(stderr,"wsi-probe error stage=%s hr=0x%08lx\n",operation,(unsigned long)hr);
    return hr;
}
#define TRY(call) do { HRESULT result_ = checked((call),#call); if (FAILED(result_)) return result_; } while (0)
#define RELEASE(ptr) do { if (ptr) IUnknown_Release((IUnknown *)(ptr)); } while (0)

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    if (message == WM_CLOSE) { PostQuitMessage(0); return 0; }
    return DefWindowProcW(window,message,wparam,lparam);
}

static HRESULT create_window(struct probe *p)
{
    WNDCLASSW wc = {0};
    RECT area;
    wc.lpfnWndProc = window_proc;
    wc.hInstance = GetModuleHandleW(NULL);
    wc.lpszClassName = L"StratosWsiPresentProbe";
    if (!RegisterClassW(&wc)) return checked(HRESULT_FROM_WIN32(GetLastError()),"RegisterClassW");
    SetProcessDPIAware();
    /* Ordinary borderless window. No exclusive fullscreen or display mode change. */
    p->window = CreateWindowExW(0,wc.lpszClassName,L"Stratos WSI present probe",WS_POPUP,
                               0,0,WIDTH,HEIGHT,NULL,NULL,wc.hInstance,NULL);
    if (!p->window) return checked(HRESULT_FROM_WIN32(GetLastError()),"CreateWindowExW");
    ShowWindow(p->window,SW_SHOWNORMAL);
    UpdateWindow(p->window);
    if (!GetClientRect(p->window,&area) || area.right-area.left != WIDTH || area.bottom-area.top != HEIGHT)
        return checked(E_FAIL,"client_size");
    return S_OK;
}

static HRESULT create_graphics(struct probe *p)
{
    DXGI_SWAP_CHAIN_DESC1 desc = {0};
    D3D12_DESCRIPTOR_HEAP_DESC heap_desc = {0};
    D3D12_COMMAND_QUEUE_DESC queue_desc = {0};
    D3D12_CPU_DESCRIPTOR_HANDLE start;
    TRY(CreateDXGIFactory2(0,&IID_IDXGIFactory2,(void **)&p->factory));
    TRY(D3D12CreateDevice(NULL,D3D_FEATURE_LEVEL_11_0,&IID_ID3D12Device,(void **)&p->device));
    queue_desc.Type = D3D12_COMMAND_LIST_TYPE_DIRECT;
    TRY(ID3D12Device_CreateCommandQueue(p->device,&queue_desc,&IID_ID3D12CommandQueue,(void **)&p->queue));
    TRY(ID3D12Device_CreateFence(p->device,0,D3D12_FENCE_FLAG_NONE,&IID_ID3D12Fence,(void **)&p->fence));
    p->event = CreateEventW(NULL,FALSE,FALSE,NULL);
    if (!p->event) return checked(HRESULT_FROM_WIN32(GetLastError()),"CreateEventW");
    desc.Width = WIDTH; desc.Height = HEIGHT;
    desc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    desc.SampleDesc.Count = 1;
    desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    desc.BufferCount = p->count;
    desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
    desc.AlphaMode = DXGI_ALPHA_MODE_IGNORE;
    desc.Scaling = DXGI_SCALING_STRETCH;
    TRY(IDXGIFactory2_CreateSwapChainForHwnd(p->factory,(IUnknown *)p->queue,p->window,&desc,NULL,NULL,&p->chain1));
    TRY(IDXGISwapChain1_QueryInterface(p->chain1,&IID_IDXGISwapChain3,(void **)&p->chain));
    heap_desc.Type = D3D12_DESCRIPTOR_HEAP_TYPE_RTV;
    heap_desc.NumDescriptors = p->count;
    TRY(ID3D12Device_CreateDescriptorHeap(p->device,&heap_desc,&IID_ID3D12DescriptorHeap,(void **)&p->heap));
    p->heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(p->heap,&start);
    const UINT step = ID3D12Device_GetDescriptorHandleIncrementSize(p->device,D3D12_DESCRIPTOR_HEAP_TYPE_RTV);
    for (UINT i=0;i<p->count;i++) {
        struct frame *f = &p->frames[i];
        TRY(IDXGISwapChain3_GetBuffer(p->chain,i,&IID_ID3D12Resource,(void **)&f->image));
        TRY(ID3D12Device_CreateCommandAllocator(p->device,queue_desc.Type,&IID_ID3D12CommandAllocator,(void **)&f->allocator));
        TRY(ID3D12Device_CreateCommandList(p->device,0,queue_desc.Type,f->allocator,NULL,
                                           &IID_ID3D12GraphicsCommandList,(void **)&f->list));
        TRY(ID3D12GraphicsCommandList_Close(f->list));
        f->rtv.ptr = start.ptr+(SIZE_T)i*step;
        ID3D12Device_CreateRenderTargetView(p->device,f->image,NULL,f->rtv);
    }
    return S_OK;
}

static UINT64 ticks(void)
{
    LARGE_INTEGER t;
    QueryPerformanceCounter(&t);
    return (UINT64)t.QuadPart;
}
static UINT64 nanoseconds(UINT64 ticks_value, UINT64 frequency)
{
    return ticks_value/frequency*1000000000ULL + ticks_value%frequency*1000000000ULL/frequency;
}
static HRESULT wait_value(struct probe *p, UINT64 target)
{
    UINT64 completed = ID3D12Fence_GetCompletedValue(p->fence);
    if (completed == UINT64_MAX) return checked(DXGI_ERROR_DEVICE_REMOVED,"GetCompletedValue");
    if (completed >= target) return S_OK;
    TRY(ID3D12Fence_SetEventOnCompletion(p->fence,target,p->event));
    DWORD wait = WaitForSingleObject(p->event,GPU_TIMEOUT_MS);
    if (wait != WAIT_OBJECT_0)
        return checked(HRESULT_FROM_WIN32(wait == WAIT_TIMEOUT ? ERROR_TIMEOUT : GetLastError()),"wait_fence");
    return S_OK;
}

static HRESULT draw_frame(struct probe *p)
{
    UINT index = IDXGISwapChain3_GetCurrentBackBufferIndex(p->chain);
    if (index >= p->count) return checked(E_FAIL,"backbuffer_index");
    struct frame *f = &p->frames[index];
    if (f->fence_value && ID3D12Fence_GetCompletedValue(p->fence) < f->fence_value) {
        UINT64 before = ticks();
        TRY(wait_value(p,f->fence_value));
        p->allocator_waits++;
        p->allocator_wait_ticks += ticks()-before;
    }
    TRY(ID3D12CommandAllocator_Reset(f->allocator));
    TRY(ID3D12GraphicsCommandList_Reset(f->list,f->allocator,NULL));
    D3D12_RESOURCE_BARRIER barrier = {0};
    barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    barrier.Transition.pResource = f->image;
    barrier.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    barrier.Transition.StateBefore = D3D12_RESOURCE_STATE_PRESENT;
    barrier.Transition.StateAfter = D3D12_RESOURCE_STATE_RENDER_TARGET;
    ID3D12GraphicsCommandList_ResourceBarrier(f->list,1,&barrier);
    /* Slow, continuous color ramp; every command list changes the output. */
    UINT phase = (UINT)(p->serial % 512);
    float blend = (float)(phase < 256 ? phase : 511-phase)/255.0f;
    float color[4] = {0.08f+0.24f*blend,0.23f,0.43f-0.17f*blend,1.0f};
    ID3D12GraphicsCommandList_ClearRenderTargetView(f->list,f->rtv,color,0,NULL);
    barrier.Transition.StateBefore = D3D12_RESOURCE_STATE_RENDER_TARGET;
    barrier.Transition.StateAfter = D3D12_RESOURCE_STATE_PRESENT;
    ID3D12GraphicsCommandList_ResourceBarrier(f->list,1,&barrier);
    TRY(ID3D12GraphicsCommandList_Close(f->list));
    ID3D12CommandList *lists[] = {(ID3D12CommandList *)f->list};
    ID3D12CommandQueue_ExecuteCommandLists(p->queue,1,lists);
    TRY(ID3D12CommandQueue_Signal(p->queue,p->fence,++p->serial));
    f->fence_value = p->serial;
    HRESULT hr = IDXGISwapChain3_Present(p->chain,p->sync,0);
    if (hr != S_OK) {
        fprintf(stderr,"wsi-probe incomplete present_status=0x%08lx\n",(unsigned long)hr);
        return FAILED(hr) ? hr : E_FAIL;
    }
    return S_OK;
}

static HRESULT sample(struct probe *p, UINT seconds, const char *phase)
{
    UINT64 count = 0, begin = ticks(), now = begin;
    UINT64 frequency = (UINT64)p->frequency.QuadPart;
    UINT64 end = begin + (UINT64)seconds*frequency;
    p->allocator_waits = 0;
    p->allocator_wait_ticks = 0;
    UINT64 first_request = p->serial+1;
    while (now < end) {
        MSG message;
        while (PeekMessageW(&message,NULL,0,0,PM_REMOVE)) {
            if (message.message == WM_QUIT) return checked(E_ABORT,"window_closed");
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
        TRY(draw_frame(p));
        count++;
        now = ticks();
    }
    printf("wsi-probe phase=%s pid=%lu first_request=%llu last_request=%llu present_s_ok=%llu "
           "qpc_start_ns=%llu qpc_end_ns=%llu allocator_wait_calls=%u allocator_wait_ns=%llu\n",
           phase,(unsigned long)GetCurrentProcessId(),first_request,p->serial,count,nanoseconds(begin,frequency),
           nanoseconds(now,frequency),p->allocator_waits,nanoseconds(p->allocator_wait_ticks,frequency));
    return S_OK;
}

static int parse_value(const char *arg, unsigned min, unsigned max, UINT *out)
{
    char *end;
    if (!*arg || *arg < '0' || *arg > '9') return 0;
    unsigned long value = strtoul(arg,&end,10);
    if (*end || value > max || value < min) return 0;
    *out = (UINT)value;
    return 1;
}

int main(int argc, char **argv)
{
    struct probe p = {.count=3,.sync=0};
    UINT seconds = 12;
    BOOL shell = FALSE;
    for (int i=1;i<argc;i+=2) {
        if (i+1 < argc) {
            if (!strcmp(argv[i],"--sync") && parse_value(argv[i+1],0,1,&p.sync)) continue;
            if (!strcmp(argv[i],"--seconds") && parse_value(argv[i+1],3,120,&seconds)) continue;
            if (!strcmp(argv[i],"--buffers") && parse_value(argv[i+1],2,4,&p.count)) continue;
            if (!strcmp(argv[i],"--desktop") && !strcmp(argv[i+1],"shell")) { shell = TRUE; continue; }
        }
        fputs("Usage: StratosWsiProbe.exe [--sync 0|1] [--seconds 3..120] [--buffers 2..4] [--desktop shell]\n",stderr);
        return 2;
    }
    setvbuf(stdout,NULL,_IONBF,0);
    /* Wine clients launched outside Winlator may inherit an empty desktop. */
    if (shell) {
        HDESK desk = OpenDesktopW(L"shell",0,FALSE,DESKTOP_READOBJECTS | DESKTOP_ENUMERATE |
                                  DESKTOP_WRITEOBJECTS | DESKTOP_CREATEWINDOW);
        if (!desk || !SetThreadDesktop(desk)) {
            fprintf(stderr,"wsi-probe shell unavailable error=%lu\n",(unsigned long)GetLastError());
            return 1;
        }
    }
    if (!QueryPerformanceFrequency(&p.frequency) || p.frequency.QuadPart <= 0) return 1;
    printf("wsi-probe pid=%lu size=%ux%u sync=%u dxgi_buffers=%u warmup_s=2 sample_s=%u\n",
           (unsigned long)GetCurrentProcessId(),WIDTH,HEIGHT,p.sync,p.count,seconds);
    HRESULT hr = create_window(&p);
    if (SUCCEEDED(hr)) hr = create_graphics(&p);
    if (SUCCEEDED(hr)) hr = sample(&p,2,"warmup");
    if (SUCCEEDED(hr)) hr = sample(&p,seconds,"steady");
    if (p.serial && p.queue && p.fence && p.event) {
        HRESULT drain = checked(ID3D12CommandQueue_Signal(p.queue,p.fence,++p.serial),"final_signal");
        if (SUCCEEDED(drain)) drain = wait_value(&p,p.serial);
        if (SUCCEEDED(hr)) hr = drain;
    }
    for (UINT i=0;i<p.count;i++) {
        RELEASE(p.frames[i].list); RELEASE(p.frames[i].allocator); RELEASE(p.frames[i].image);
    }
    RELEASE(p.heap); RELEASE(p.chain); RELEASE(p.chain1); RELEASE(p.fence); RELEASE(p.queue);
    RELEASE(p.device); RELEASE(p.factory);
    if (p.event) CloseHandle(p.event);
    if (p.window) DestroyWindow(p.window);
    printf("wsi-probe result=0x%08lx\n",(unsigned long)hr);
    return FAILED(hr);
}
