/* Headless, synthetic D3D12 command allocator pressure and readback probe. */
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#define INITGUID
#include <windows.h>
#include <dxgi1_4.h>
#include <d3d12.h>
#include <fcntl.h>
#include <inttypes.h>
#include <io.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

enum {
    BURST_LISTS = 96,
    LOW_LISTS = 4,
    CHUNK_BYTES = 4096,
    CHUNKS_PER_LIST = 64,
    FENCE_TIMEOUT_MS = 10000,
};

struct probe {
    ID3D12Device *device;
    ID3D12CommandQueue *queue;
    ID3D12CommandAllocator *main_allocator, *witness_allocator;
    ID3D12Fence *fence;
    ID3D12Resource *upload, *readback;
    ID3D12GraphicsCommandList *lists[BURST_LISTS];
    uint32_t *upload_words;
    uint64_t serial, frequency;
    HANDLE event;
    FILE *report;
    bool witness, churn, submitted;
};

static HRESULT check(HRESULT hr, const char *stage)
{
    if (FAILED(hr))
        fprintf(stderr, "cmdpool-probe error stage=%s hr=0x%08" PRIx32 "\n", stage, (uint32_t)hr);
    return hr;
}

#define TRY(call) do { HRESULT hr_ = check((call), #call); if (FAILED(hr_)) return hr_; } while (0)
#define RELEASE(ptr) do { if (ptr) IUnknown_Release((IUnknown *)(ptr)); } while (0)

static uint64_t qpc(void)
{
    LARGE_INTEGER reading;
    QueryPerformanceCounter(&reading);
    return (uint64_t)reading.QuadPart;
}

static uint64_t ns(const struct probe *p, uint64_t ticks)
{
    return (uint64_t)((long double)ticks * 1000000000.0L / (long double)p->frequency);
}

static uint32_t pattern(uint32_t batch, uint32_t word)
{
    uint32_t value = word * UINT32_C(0x9e3779b9) + batch * UINT32_C(0x85ebca6b);
    return value ^ (value >> 16);
}

static FILE *open_report(void)
{
    if (!CreateDirectoryA("C:\\stratos-xr", NULL) && GetLastError() != ERROR_ALREADY_EXISTS)
        return NULL;
    for (unsigned retry = 0; retry < 16; retry++)
    {
        char path[128];
        snprintf(path, sizeof(path), "C:\\stratos-xr\\cmdpool-probe-%lu-%" PRIu64 "-%u.csv",
                (unsigned long)GetCurrentProcessId(), (uint64_t)GetTickCount64(), retry);
        HANDLE handle = CreateFileA(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
        if (handle == INVALID_HANDLE_VALUE)
        {
            DWORD error = GetLastError();
            if (error == ERROR_FILE_EXISTS || error == ERROR_ALREADY_EXISTS)
                continue;
            return NULL;
        }
        int fd = _open_osfhandle((intptr_t)handle, _O_WRONLY | _O_TEXT);
        if (fd < 0)
        {
            CloseHandle(handle);
            return NULL;
        }
        FILE *stream = _fdopen(fd, "wt");
        if (!stream)
        {
            _close(fd);
            return NULL;
        }
        fprintf(stderr, "cmdpool-probe report=%s\n", path);
        return stream;
    }
    return NULL;
}

static HRESULT select_adapter(IDXGIAdapter1 **out, DXGI_ADAPTER_DESC1 *desc)
{
    IDXGIFactory2 *factory = NULL;
    TRY(CreateDXGIFactory2(0, &IID_IDXGIFactory2, (void **)&factory));
    HRESULT hr;
    for (UINT i = 0;; i++)
    {
        IDXGIAdapter1 *adapter = NULL;
        hr = IDXGIFactory2_EnumAdapters1(factory, i, &adapter);
        if (FAILED(hr))
            break;
        hr = IDXGIAdapter1_GetDesc1(adapter, desc);
        if (SUCCEEDED(hr) && !(desc->Flags & DXGI_ADAPTER_FLAG_SOFTWARE))
        {
            *out = adapter;
            break;
        }
        IDXGIAdapter1_Release(adapter);
        if (FAILED(hr))
            break;
    }
    IDXGIFactory2_Release(factory);
    return check(hr, "enumerate hardware DXGI adapter");
}

static HRESULT create_buffer(ID3D12Device *device, D3D12_HEAP_TYPE type,
        D3D12_RESOURCE_STATES state, ID3D12Resource **out)
{
    const D3D12_HEAP_PROPERTIES heap = {.Type = type, .CreationNodeMask = 1, .VisibleNodeMask = 1};
    const D3D12_RESOURCE_DESC info = {
        .Dimension = D3D12_RESOURCE_DIMENSION_BUFFER,
        .Width = BURST_LISTS * CHUNKS_PER_LIST * CHUNK_BYTES,
        .Height = 1,
        .DepthOrArraySize = 1,
        .MipLevels = 1,
        .SampleDesc = {.Count = 1},
        .Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR,
    };
    return check(ID3D12Device_CreateCommittedResource(device, &heap, D3D12_HEAP_FLAG_NONE,
            &info, state, NULL, &IID_ID3D12Resource, (void **)out), "CreateCommittedResource");
}

static HRESULT init(struct probe *p, DXGI_ADAPTER_DESC1 *adapter_desc)
{
    IDXGIAdapter1 *adapter = NULL;
    const D3D12_COMMAND_QUEUE_DESC queue_info = {.Type = D3D12_COMMAND_LIST_TYPE_DIRECT};
    const D3D12_RANGE no_read = {0, 0};

    TRY(select_adapter(&adapter, adapter_desc));
    HRESULT hr = D3D12CreateDevice((IUnknown *)adapter, D3D_FEATURE_LEVEL_11_0, &IID_ID3D12Device, (void **)&p->device);
    IDXGIAdapter1_Release(adapter);
    TRY(hr);
    TRY(ID3D12Device_CreateCommandQueue(p->device, &queue_info, &IID_ID3D12CommandQueue, (void **)&p->queue));
    TRY(ID3D12Device_CreateCommandAllocator(p->device, queue_info.Type,
            &IID_ID3D12CommandAllocator, (void **)&p->main_allocator));
    if (p->witness)
        TRY(ID3D12Device_CreateCommandAllocator(p->device, queue_info.Type,
                &IID_ID3D12CommandAllocator, (void **)&p->witness_allocator));
    TRY(ID3D12Device_CreateFence(p->device, 0, D3D12_FENCE_FLAG_NONE, &IID_ID3D12Fence, (void **)&p->fence));
    p->event = CreateEventW(NULL, FALSE, FALSE, NULL);
    if (!p->event)
        return check(HRESULT_FROM_WIN32(GetLastError()), "CreateEventW");
    TRY(create_buffer(p->device, D3D12_HEAP_TYPE_UPLOAD, D3D12_RESOURCE_STATE_GENERIC_READ, &p->upload));
    TRY(create_buffer(p->device, D3D12_HEAP_TYPE_READBACK, D3D12_RESOURCE_STATE_COPY_DEST, &p->readback));
    TRY(ID3D12Resource_Map(p->upload, 0, &no_read, (void **)&p->upload_words));
    return S_OK;
}

static HRESULT run_batch(struct probe *p, ID3D12CommandAllocator *allocator, const char *phase,
        unsigned step, unsigned count, unsigned chunks)
{
    ID3D12CommandList *submit[BURST_LISTS];
    const SIZE_T bytes = (SIZE_T)count * chunks * CHUNK_BYTES;
    const uint32_t words = (uint32_t)(bytes / sizeof(uint32_t));
    const uint64_t serial = p->serial + 1;
    const uint64_t start = qpc();
    uint64_t sample[7];

    for (uint32_t i = 0; i < words; i++)
        p->upload_words[i] = pattern((uint32_t)serial, i);
    sample[0] = qpc();
    for (unsigned i = 0; i < count; i++)
    {
        TRY(ID3D12Device_CreateCommandList(p->device, 0, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator,
                NULL, &IID_ID3D12GraphicsCommandList, (void **)&p->lists[i]));
        for (unsigned j = 0; j < chunks; j++)
        {
            /* Visit all 64 chunks in nonconsecutive order. The witness has just one copy. */
            const uint64_t offset = ((uint64_t)i * chunks + (j * 17 % chunks)) * CHUNK_BYTES;
            ID3D12GraphicsCommandList_CopyBufferRegion(p->lists[i], p->readback, offset, p->upload, offset, CHUNK_BYTES);
        }
        TRY(ID3D12GraphicsCommandList_Close(p->lists[i]));
        submit[i] = (ID3D12CommandList *)p->lists[i];
    }
    sample[1] = qpc();
    /* Only the queue, after its copy commands, signals the fence. */
    TRY(ID3D12Fence_SetEventOnCompletion(p->fence, serial, p->event));
    p->submitted = true;
    ID3D12CommandQueue_ExecuteCommandLists(p->queue, count, submit);
    TRY(ID3D12CommandQueue_Signal(p->queue, p->fence, serial));
    sample[2] = qpc();
    DWORD wait_result = WaitForSingleObject(p->event, FENCE_TIMEOUT_MS);
    if (wait_result != WAIT_OBJECT_0)
    {
        fprintf(stderr, "cmdpool-probe fence_wait phase=%s step=%u result=%lu\n", phase, step, (unsigned long)wait_result);
        return E_FAIL;
    }
    const uint64_t observed = ID3D12Fence_GetCompletedValue(p->fence);
    if (observed != serial)
    {
        fprintf(stderr, "cmdpool-probe bad_fence expected=%" PRIu64 " actual=%" PRIu64 "\n", serial, observed);
        return E_FAIL;
    }
    p->submitted = false;
    p->serial = serial;
    sample[3] = qpc();

    for (unsigned i = 0; i < count; i++)
    {
        ID3D12GraphicsCommandList_Release(p->lists[i]);
        p->lists[i] = NULL;
    }
    sample[4] = qpc();
    TRY(ID3D12CommandAllocator_Reset(allocator));
    sample[5] = qpc();

    const D3D12_RANGE data_read = {0, bytes}, no_write = {0, 0};
    const uint32_t *actual = NULL;
    uint64_t word_sum = 0;
    TRY(ID3D12Resource_Map(p->readback, 0, &data_read, (void **)&actual));
    for (uint32_t i = 0; i < words; i++)
    {
        const uint32_t want = pattern((uint32_t)serial, i);
        if (actual[i] != want)
        {
            fprintf(stderr, "cmdpool-probe bad_readback phase=%s step=%u word=%" PRIu32
                    " expected=%08" PRIx32 " actual=%08" PRIx32 "\n", phase, step, i, want, actual[i]);
            ID3D12Resource_Unmap(p->readback, 0, &no_write);
            return E_FAIL;
        }
        word_sum += actual[i];
    }
    ID3D12Resource_Unmap(p->readback, 0, &no_write);
    sample[6] = qpc();

    fprintf(p->report, "%s,%u,%u,%u,%zu,%" PRIu64 ",%" PRIu64 ",%" PRIu64
            ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 "\n",
            phase, step, count, chunks, (size_t)bytes, serial, observed,
            ns(p, sample[0] - start), ns(p, sample[1] - sample[0]), ns(p, sample[2] - sample[1]),
            ns(p, sample[3] - sample[2]), ns(p, sample[4] - sample[3]), ns(p, sample[5] - sample[4]),
            ns(p, sample[6] - sample[5]), word_sum);
    return fflush(p->report) == 0 ? S_OK : check(E_FAIL, "write batch report");
}

static void cleanup(struct probe *p)
{
    for (unsigned i = 0; i < BURST_LISTS; i++)
        RELEASE(p->lists[i]);
    if (p->upload_words)
        ID3D12Resource_Unmap(p->upload, 0, NULL);
    RELEASE(p->readback);
    RELEASE(p->upload);
    RELEASE(p->fence);
    RELEASE(p->witness_allocator);
    RELEASE(p->main_allocator);
    RELEASE(p->queue);
    RELEASE(p->device);
    if (p->event)
        CloseHandle(p->event);
}

static HRESULT run(struct probe *p)
{
    char toggle[8];
    const bool trim = GetEnvironmentVariableA("VKD3D_WINDOW_CMDPOOL_TRIM", toggle, sizeof(toggle)) == 1 && toggle[0] == '1';
    const unsigned lows = p->churn ? 3 : 6;
    const unsigned repeats = p->churn ? 10 : 1;
    DXGI_ADAPTER_DESC1 desc = {0};
    const uint64_t begin = qpc();
    TRY(init(p, &desc));
    fprintf(p->report, "# cmdpool-probe-v1,pid=%lu,requested_trim=%d,witness=%d,churn=%d,vendor=%04x,device=%04x,"
            "qpc_hz=%" PRIu64 ",init_ns=%" PRIu64 "\n",
            (unsigned long)GetCurrentProcessId(), trim, p->witness, p->churn, desc.VendorId, desc.DeviceId,
            p->frequency, ns(p, qpc() - begin));
    fputs("phase,step,lists,copies_per_list,verified_bytes,fence_submitted,fence_observed,fill_ns,record_ns,"
            "submit_ns,wait_ns,release_ns,reset_ns,verify_ns,word_sum\n", p->report);
    if (fflush(p->report))
        return check(E_FAIL, "write report header");

    for (unsigned step = 0; step <= (lows + 1) * repeats; step++)
    {
        const bool low = step % (lows + 1) != 0;
        const char *phase = low ? "low" : step == 0 ? "burst" : "reburst";
        TRY(run_batch(p, p->main_allocator, phase, step, low ? LOW_LISTS : BURST_LISTS, CHUNKS_PER_LIST));
        if (p->witness)
            TRY(run_batch(p, p->witness_allocator, "witness", step, 1, 1));
    }
    fprintf(p->report, "# ok,batches=%" PRIu64 "\n", p->serial);
    return fflush(p->report) == 0 ? S_OK : check(E_FAIL, "write final report");
}

int main(int argc, char **argv)
{
    struct probe p = {.report = stdout};
    LARGE_INTEGER frequency;
    bool file_report = false;
    for (int i = 1; i < argc; i++)
    {
        if (!strcmp(argv[i], "--report") && !file_report)
            file_report = true;
        else if (!strcmp(argv[i], "--witness") && !p.witness)
            p.witness = true;
        else if (!strcmp(argv[i], "--churn") && !p.churn)
            p.churn = true;
        else
        {
            fputs("usage: cmdpool-probe.exe [--report] [--witness] [--churn]\n", stderr);
            return 2;
        }
    }
    if (!QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0)
    {
        fputs("cmdpool-probe failed to query QPC frequency\n", stderr);
        return 1;
    }
    p.frequency = (uint64_t)frequency.QuadPart;
    if (file_report && !(p.report = open_report()))
    {
        fputs("cmdpool-probe failed to create unique report in C:\\stratos-xr\n", stderr);
        return 1;
    }

    HRESULT hr = run(&p);
    if (FAILED(hr))
        fprintf(p.report, "# failed,hr=0x%08" PRIx32 "\n", (uint32_t)hr);
    if (file_report)
    {
        if (fclose(p.report) && SUCCEEDED(hr))
            hr = check(E_FAIL, "close report");
    }
    else if (fflush(p.report) && SUCCEEDED(hr))
        hr = check(E_FAIL, "flush report");
    fflush(stderr);
    /* A timed-out submission may still be in flight. Leave its objects to process teardown. */
    if (p.submitted)
        ExitProcess(1);
    cleanup(&p);
    return FAILED(hr) ? 1 : 0;
}
