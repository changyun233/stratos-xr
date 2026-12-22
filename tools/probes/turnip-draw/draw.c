#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#define INITGUID
#include <windows.h>
#include <dxgi1_4.h>
#include <d3d12.h>
#include <stdint.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <wchar.h>
#include "workload.h"
#include "vs_flat_color.h"
#include "ps_color.h"

enum { MAX_FRAMES = 256, WAIT_MS = 30000 };
#define FORMAT DXGI_FORMAT_R8G8B8A8_UNORM
#define L(fn, ...) ID3D12GraphicsCommandList4_##fn(s->list, __VA_ARGS__)
#define D(fn, ...) ID3D12Device_##fn(s->device, __VA_ARGS__)
#define CHECK(expr) do { HRESULT hr_ = (expr); if (FAILED(hr_)) { \
    fprintf(stderr, "error line=%d hr=%08lx stage=%s\n", __LINE__, (unsigned long)hr_, #expr); return 0; } } while (0)
#define RELEASE(obj) do { if (obj) IUnknown_Release((IUnknown *)(obj)); } while (0)

struct state {
    IDXGIFactory1 *factory;
    IDXGIAdapter1 *adapter;
    ID3D12Device *device;
    ID3D12CommandQueue *queue;
    ID3D12CommandAllocator *alloc;
    ID3D12GraphicsCommandList4 *list;
    ID3D12Fence *fence;
    ID3D12RootSignature *root;
    ID3D12PipelineState *pso;
    ID3D12DescriptorHeap *rtvs;
    ID3D12Resource *rt, *timestamps, *pixels;
    ID3D12QueryHeap *qh;
    D3D12_CPU_DESCRIPTOR_HANDLE rtv;
    D3D12_PLACED_SUBRESOURCE_FOOTPRINT fp;
    UINT64 pixel_bytes, next_signal, frequency;
    LARGE_INTEGER qpc_freq;
    HANDLE event;
    int in_flight;
};
struct options { unsigned rounds, frames, warmup; int mode; };

static int gpu_device(struct state *s)
{
    CHECK(CreateDXGIFactory1(&IID_IDXGIFactory1, (void **)&s->factory));
    for (UINT i = 0; ; i++) {
        IDXGIAdapter1 *a = NULL;
        HRESULT hr = IDXGIFactory1_EnumAdapters1(s->factory, i, &a);
        if (hr == DXGI_ERROR_NOT_FOUND) break;
        CHECK(hr);
        DXGI_ADAPTER_DESC1 d = {0};
        hr = IDXGIAdapter1_GetDesc1(a, &d);
        if (FAILED(hr)) { RELEASE(a); CHECK(hr); }
        if (!(d.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) && wcsstr(d.Description, L"Adreno")) {
            s->adapter = a;
            printf("adapter=Adreno vendor=%04x device=%04x\n", d.VendorId, d.DeviceId);
            CHECK(D3D12CreateDevice((IUnknown *)a, D3D_FEATURE_LEVEL_11_0, &IID_ID3D12Device, (void **)&s->device));
            return 1;
        }
        RELEASE(a);
    }
    fprintf(stderr, "no non-software DXGI adapter named Adreno\n");
    return 0;
}

static int make_resource(struct state *s, D3D12_RESOURCE_DESC *desc, D3D12_HEAP_TYPE type,
                         D3D12_RESOURCE_STATES initial, ID3D12Resource **out)
{
    D3D12_HEAP_PROPERTIES hp = {.Type = type, .CreationNodeMask = 1, .VisibleNodeMask = 1};
    CHECK(D(CreateCommittedResource, &hp, D3D12_HEAP_FLAG_NONE, desc, initial, NULL,
            &IID_ID3D12Resource, (void **)out));
    return 1;
}

static int setup(struct state *s)
{
    if (!gpu_device(s)) return 0;
    D3D12_FEATURE_DATA_D3D12_OPTIONS5 opt = {0};
    CHECK(D(CheckFeatureSupport, D3D12_FEATURE_D3D12_OPTIONS5, &opt, sizeof(opt)));
    printf("d3d12_render_pass_tier=%d\n", (int)opt.RenderPassesTier);
    D3D12_COMMAND_QUEUE_DESC q = {.Type = D3D12_COMMAND_LIST_TYPE_DIRECT};
    CHECK(D(CreateCommandQueue, &q, &IID_ID3D12CommandQueue, (void **)&s->queue));
    CHECK(ID3D12CommandQueue_GetTimestampFrequency(s->queue, &s->frequency));
    if (!s->frequency || !QueryPerformanceFrequency(&s->qpc_freq) || !s->qpc_freq.QuadPart) return 0;
    CHECK(D(CreateCommandAllocator, q.Type, &IID_ID3D12CommandAllocator, (void **)&s->alloc));
    CHECK(D(CreateCommandList, 0, q.Type, s->alloc, NULL, &IID_ID3D12GraphicsCommandList4, (void **)&s->list));
    CHECK(ID3D12GraphicsCommandList4_Close(s->list));
    CHECK(D(CreateFence, 0, D3D12_FENCE_FLAG_NONE, &IID_ID3D12Fence, (void **)&s->fence));
    s->event = CreateEventW(NULL, FALSE, FALSE, NULL);
    if (!s->event) return 0;
    D3D12_ROOT_PARAMETER par = {.ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS,
        .ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL, .Constants = {.Num32BitValues = 4}};
    D3D12_ROOT_SIGNATURE_DESC rs = {.NumParameters = 1, .pParameters = &par};
    ID3DBlob *blob = NULL, *errors = NULL;
    HRESULT hr = D3D12SerializeRootSignature(&rs, D3D_ROOT_SIGNATURE_VERSION_1, &blob, &errors);
    RELEASE(errors);
    CHECK(hr);
    hr = D(CreateRootSignature, 0, ID3D10Blob_GetBufferPointer(blob), ID3D10Blob_GetBufferSize(blob),
           &IID_ID3D12RootSignature, (void **)&s->root);
    RELEASE(blob);
    CHECK(hr);
    D3D12_GRAPHICS_PIPELINE_STATE_DESC p = {0};
    p.pRootSignature = s->root;
    p.VS = vs_flat_color_dxbc;
    p.PS = ps_color_dxbc;
    p.SampleMask = UINT_MAX;
    p.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    p.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    p.RasterizerState.DepthClipEnable = TRUE;
    p.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
    p.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_ALWAYS;
    p.BlendState.RenderTarget[0] = (D3D12_RENDER_TARGET_BLEND_DESC){
        .BlendEnable = TRUE, .SrcBlend = D3D12_BLEND_INV_DEST_COLOR, .DestBlend = D3D12_BLEND_INV_SRC_COLOR,
        .BlendOp = D3D12_BLEND_OP_ADD, .SrcBlendAlpha = D3D12_BLEND_ONE, .DestBlendAlpha = D3D12_BLEND_ZERO,
        .BlendOpAlpha = D3D12_BLEND_OP_ADD, .LogicOp = D3D12_LOGIC_OP_NOOP, .RenderTargetWriteMask = 15};
    p.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    p.NumRenderTargets = 1; p.RTVFormats[0] = FORMAT; p.SampleDesc.Count = 1;
    CHECK(D(CreateGraphicsPipelineState, &p, &IID_ID3D12PipelineState, (void **)&s->pso));
    D3D12_RESOURCE_DESC rt = {.Dimension=D3D12_RESOURCE_DIMENSION_TEXTURE2D, .Width=WIDTH,
        .Height=HEIGHT, .DepthOrArraySize=1, .MipLevels=1, .Format=FORMAT,
        .SampleDesc={1,0}, .Flags=D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET};
    if (!make_resource(s, &rt, D3D12_HEAP_TYPE_DEFAULT, D3D12_RESOURCE_STATE_RENDER_TARGET, &s->rt)) return 0;
    UINT rows; UINT64 row_size;
    D(GetCopyableFootprints, &rt, 0, 1, 0, &s->fp, &rows, &row_size, &s->pixel_bytes);
    if (rows != HEIGHT || row_size != WIDTH*4u || s->fp.Footprint.RowPitch < row_size ||
        s->pixel_bytes != s->fp.Offset + (rows-1u)*(UINT64)s->fp.Footprint.RowPitch + row_size) return 0;
    D3D12_RESOURCE_DESC buf = {.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER, .Width=s->pixel_bytes,
        .Height=1,.DepthOrArraySize=1,.MipLevels=1,.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR,.SampleDesc={1,0}};
    if (!make_resource(s,&buf,D3D12_HEAP_TYPE_READBACK,D3D12_RESOURCE_STATE_COPY_DEST,&s->pixels)) return 0;
    buf.Width = 16;
    if (!make_resource(s,&buf,D3D12_HEAP_TYPE_READBACK,D3D12_RESOURCE_STATE_COPY_DEST,&s->timestamps)) return 0;
    D3D12_DESCRIPTOR_HEAP_DESC dh = {.Type=D3D12_DESCRIPTOR_HEAP_TYPE_RTV,.NumDescriptors=1};
    CHECK(D(CreateDescriptorHeap,&dh,&IID_ID3D12DescriptorHeap,(void **)&s->rtvs));
    s->rtvs->lpVtbl->GetCPUDescriptorHandleForHeapStart(s->rtvs, &s->rtv);
    D(CreateRenderTargetView, s->rt, NULL, s->rtv);
    D3D12_QUERY_HEAP_DESC qh = {.Type=D3D12_QUERY_HEAP_TYPE_TIMESTAMP,.Count=2};
    CHECK(D(CreateQueryHeap,&qh,&IID_ID3D12QueryHeap,(void **)&s->qh));
    return 1;
}

static int reset_list(struct state *s)
{
    CHECK(ID3D12CommandAllocator_Reset(s->alloc));
    CHECK(L(Reset, s->alloc, NULL));
    return 1;
}

static int submit(struct state *s, double *wall_ms)
{
    CHECK(ID3D12GraphicsCommandList4_Close(s->list));
    ID3D12CommandList *lists[] = {(ID3D12CommandList *)s->list};
    LARGE_INTEGER start, end;
    if (!QueryPerformanceCounter(&start)) return 0;
    s->in_flight = 1;
    ID3D12CommandQueue_ExecuteCommandLists(s->queue, 1, lists);
    CHECK(ID3D12CommandQueue_Signal(s->queue, s->fence, ++s->next_signal));
    CHECK(ID3D12Fence_SetEventOnCompletion(s->fence, s->next_signal, s->event));
    DWORD wait = WaitForSingleObject(s->event, WAIT_MS);
    UINT64 complete = ID3D12Fence_GetCompletedValue(s->fence);
    if (wait != WAIT_OBJECT_0 || complete == UINT64_MAX || complete < s->next_signal) {
        fprintf(stderr, "fence failure wait=%lu removed=%08lx\n", (unsigned long)wait,
                (unsigned long)ID3D12Device_GetDeviceRemovedReason(s->device));
        return 0;
    }
    s->in_flight = 0;
    if (!QueryPerformanceCounter(&end) || end.QuadPart < start.QuadPart) return 0;
    *wall_ms = (end.QuadPart - start.QuadPart) * 1000.0 / s->qpc_freq.QuadPart;
    return 1;
}

static int draw_frame(struct state *s, int high, unsigned seed, double *gpu_ms, double *wall_ms)
{
    if (!reset_list(s)) return 0;
    D3D12_VIEWPORT vp = {0, 0, WIDTH, HEIGHT, 0, 1};
    L(SetGraphicsRootSignature, s->root);
    L(SetPipelineState, s->pso);
    L(IASetPrimitiveTopology, D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    L(RSSetViewports, 1, &vp);
    D3D12_RENDER_PASS_RENDER_TARGET_DESC pass = {0};
    pass.cpuDescriptor = s->rtv;
    pass.BeginningAccess.Type = D3D12_RENDER_PASS_BEGINNING_ACCESS_TYPE_CLEAR;
    pass.BeginningAccess.Clear.ClearValue.Format = FORMAT;
    pass.BeginningAccess.Clear.ClearValue.Color[3] = 1;
    pass.EndingAccess.Type = D3D12_RENDER_PASS_ENDING_ACCESS_TYPE_PRESERVE;
    L(EndQuery, s->qh, D3D12_QUERY_TYPE_TIMESTAMP, 0);
    L(BeginRenderPass, 1, &pass, NULL, D3D12_RENDER_PASS_FLAG_NONE);
    for (int i = 0; i < DRAW_COUNT; i++) {
        struct rect r = draw_rect(high, i);
        unsigned c = colour_mask(seed, i);
        float colour[4] = {!!(c & 1), !!(c & 2), !!(c & 4), 1};
        D3D12_RECT scissor = {r.x0, r.y0, r.x1, r.y1};
        L(RSSetScissorRects, 1, &scissor);
        L(SetGraphicsRoot32BitConstants, 0, 4, colour, 0);
        L(DrawInstanced, 3, 1, 0, 0);
    }
    ID3D12GraphicsCommandList4_EndRenderPass(s->list);
    L(EndQuery, s->qh, D3D12_QUERY_TYPE_TIMESTAMP, 1);
    L(ResolveQueryData, s->qh, D3D12_QUERY_TYPE_TIMESTAMP, 0, 2, s->timestamps, 0);
    if (!submit(s, wall_ms)) return 0;
    UINT64 *ticks;
    D3D12_RANGE range = {0,16}, none = {0,0};
    CHECK(ID3D12Resource_Map(s->timestamps, 0, &range, (void **)&ticks));
    UINT64 begin = ticks[0], end = ticks[1];
    ID3D12Resource_Unmap(s->timestamps, 0, &none);
    if (end <= begin) { fprintf(stderr,"invalid GPU timestamps\n"); return 0; }
    *gpu_ms = (end - begin) * 1000.0 / s->frequency;
    return 1;
}

/* Reconstruct each scan line using XOR start/end events. Every interior texel
 * receives a mask exactly when the GPU scissor covers it. No frame-sized reference. */
static int verify(struct state *s, int high, unsigned seed, UINT64 *digest)
{
    if (!reset_list(s)) return 0;
    D3D12_RESOURCE_BARRIER b = {.Type=D3D12_RESOURCE_BARRIER_TYPE_TRANSITION};
    b.Transition.pResource = s->rt;
    b.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    b.Transition.StateBefore = D3D12_RESOURCE_STATE_RENDER_TARGET;
    b.Transition.StateAfter = D3D12_RESOURCE_STATE_COPY_SOURCE;
    L(ResourceBarrier, 1, &b);
    D3D12_TEXTURE_COPY_LOCATION src = {.pResource=s->rt,.Type=D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX,.SubresourceIndex=0};
    D3D12_TEXTURE_COPY_LOCATION dst = {.pResource=s->pixels,.Type=D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT,.PlacedFootprint=s->fp};
    L(CopyTextureRegion, &dst, 0, 0, 0, &src, NULL);
    b.Transition.StateBefore = D3D12_RESOURCE_STATE_COPY_SOURCE;
    b.Transition.StateAfter = D3D12_RESOURCE_STATE_RENDER_TARGET;
    L(ResourceBarrier, 1, &b);
    double unused;
    if (!submit(s, &unused)) return 0;
    D3D12_RANGE range = {(SIZE_T)s->fp.Offset,(SIZE_T)s->pixel_bytes}, none={0,0};
    uint8_t *data;
    CHECK(ID3D12Resource_Map(s->pixels, 0, &range, (void **)&data));
    UINT64 hash = UINT64_C(14695981039346656037);
    unsigned bad = 0;
    for (int y=0; y<HEIGHT; ++y) {
        uint8_t edges[WIDTH+1] = {0}, mask = 0;
        for (int i=0; i<DRAW_COUNT; ++i) {
            struct rect r = draw_rect(high,i);
            if (y >= r.y0 && y < r.y1) {
                uint8_t c = (uint8_t)colour_mask(seed,i);
                edges[r.x0] ^= c; edges[r.x1] ^= c;
            }
        }
        const uint32_t *row = (const uint32_t *)(data+s->fp.Offset+(size_t)y*s->fp.Footprint.RowPitch);
        for (int x=0; x<WIDTH; ++x) {
            mask ^= edges[x];
            uint32_t actual=row[x], ref=packed(mask);
            if (actual != ref) {
                if (bad == 0)
                    fprintf(stderr,"pixel mismatch x=%d y=%d actual=%08x expected=%08x\n",x,y,actual,ref);
                ++bad;
            }
            hash = (hash ^ actual) * UINT64_C(1099511628211);
        }
    }
    ID3D12Resource_Unmap(s->pixels, 0, &none);
    *digest = hash;
    if (bad) fprintf(stderr,"mismatches=%u\n",bad);
    return !bad;
}

static int compare_double(const void *a,const void *b)
{
    double x=*(const double *)a, y=*(const double *)b;
    return (x>y)-(x<y);
}

static int run_mode(struct state *s, int high, struct options o)
{
    const char *name = high ? "high":"low";
    uint64_t area = 0;
    for (int i=0;i<DRAW_COUNT;i++) {
        struct rect r=draw_rect(high,i);
        area+=(uint64_t)(r.x1-r.x0)*(r.y1-r.y0);
    }
    printf("workload=%s draws=%d covered_pixels=%" PRIu64 " overdraw=%.4f\n", name,DRAW_COUNT,area,(double)area/(WIDTH*HEIGHT));
    double g,w;
    for (unsigned i=0;i<o.warmup;i++) if (!draw_frame(s,high,0,&g,&w)) return 0;
    for (unsigned round=0;round<o.rounds;round++) {
        double values[MAX_FRAMES], total=0, wall=0;
        for (unsigned f=0;f<o.frames;f++) {
            if (!draw_frame(s,high,round,&g,&w)) return 0;
            values[f]=g; total+=g; wall+=w;
        }
        UINT64 digest;
        if (!verify(s,high,round,&digest)) return 0;
        qsort(values,o.frames,sizeof(*values),compare_double);
        printf("round workload=%s round=%u frames=%u gpu_mean_ms=%.4f gpu_p50_ms=%.4f gpu_p95_ms=%.4f submit_wait_mean_ms=%.4f pixels=%d digest=%016" PRIx64 "\n",
               name,round,o.frames,total/o.frames,values[(o.frames-1)/2],values[(95*o.frames+99)/100-1],
               wall/o.frames,WIDTH*HEIGHT,(uint64_t)digest);
    }
    return 1;
}

static int number(const char *str, unsigned max, unsigned *value)
{
    if (!*str || strspn(str,"0123456789") != strlen(str)) return 0;
    unsigned long n=strtoul(str,NULL,10);
    if (!n || n>max) return 0;
    *value=(unsigned)n;
    return 1;
}

int main(int argc, char **argv)
{
    setvbuf(stdout,NULL,_IONBF,0);
    if (argc != 5) {
        fprintf(stderr,"usage: StratosDraw.exe low|high|both ROUNDS(1..100) FRAMES(1..256) WARMUP(1..256)\n");
        return 2;
    }
    struct options o={0};
    if (!strcmp(argv[1],"high")) o.mode=1;
    else if (!strcmp(argv[1],"both")) o.mode=2;
    else if (strcmp(argv[1],"low")) return 2;
    if (!number(argv[2],100,&o.rounds) || !number(argv[3],MAX_FRAMES,&o.frames) || !number(argv[4],MAX_FRAMES,&o.warmup)) return 2;
    printf("probe=v1 mode=%s rounds=%u frames=%u warmup=%u\n", argv[1], o.rounds, o.frames, o.warmup);
    struct state st={0};
    int ok=setup(&st);
    if (ok && o.mode!=1) ok=run_mode(&st,0,o);
    if (ok && o.mode!=0) ok=run_mode(&st,1,o);
    if (!st.in_flight) {
        RELEASE(st.list); RELEASE(st.alloc); RELEASE(st.pso); RELEASE(st.root);
        RELEASE(st.qh); RELEASE(st.rtvs); RELEASE(st.pixels); RELEASE(st.timestamps); RELEASE(st.rt);
        RELEASE(st.fence); RELEASE(st.queue); RELEASE(st.device); RELEASE(st.adapter); RELEASE(st.factory);
        if (st.event) CloseHandle(st.event);
    } else {
        fprintf(stderr,"GPU completion unconfirmed; terminating isolated process\n");
        ExitProcess(1);
    }
    if (ok) puts("PASS");
    return ok ? 0 : 1;
}
