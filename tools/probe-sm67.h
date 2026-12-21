// The precompiled DXIL fixture comes from the pinned vkd3d-proton submodule.
#include "cs_quad_vote.h"

static ID3D12Resource *make_buffer(ID3D12Device *device, D3D12_HEAP_TYPE type, UINT size,
                                   D3D12_RESOURCE_STATES state)
{
    D3D12_HEAP_PROPERTIES props = {.Type = type, .CreationNodeMask = 1, .VisibleNodeMask = 1};
    D3D12_RESOURCE_DESC desc = {
        .Dimension = D3D12_RESOURCE_DIMENSION_BUFFER, .Width = size, .Height = 1,
        .DepthOrArraySize = 1, .MipLevels = 1, .SampleDesc = {.Count = 1},
        .Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR,
        .Flags = type == D3D12_HEAP_TYPE_DEFAULT ? D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS : 0
    };
    ID3D12Resource *resource;
    check("buffer", ID3D12Device_CreateCommittedResource(device, &props, D3D12_HEAP_FLAG_NONE,
            &desc, state, NULL, &IID_ID3D12Resource, (void **)&resource));
    return resource;
}

static void test_quad_vote(ID3D12Device *device, ID3D12CommandQueue *queue,
                           ID3D12Fence *fence, HANDLE event)
{
    D3D12_ROOT_PARAMETER params[2] = {
        {.ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV},
        {.ParameterType = D3D12_ROOT_PARAMETER_TYPE_UAV}
    };
    D3D12_ROOT_SIGNATURE_DESC desc = {.NumParameters = 2, .pParameters = params};
    ID3DBlob *blob;
    ID3D12RootSignature *root;
    PFN_D3D12_SERIALIZE_ROOT_SIGNATURE serialize =
            (void *)load("d3d12.dll", "D3D12SerializeRootSignature");
    check("serialize", serialize(&desc, D3D_ROOT_SIGNATURE_VERSION_1, &blob, NULL));
    check("rootSignature", ID3D12Device_CreateRootSignature(device, 0,
            blob->lpVtbl->GetBufferPointer(blob), blob->lpVtbl->GetBufferSize(blob),
            &IID_ID3D12RootSignature, (void **)&root));
    blob->lpVtbl->Release(blob);

    D3D12_COMPUTE_PIPELINE_STATE_DESC pipeline = {.pRootSignature = root, .CS = cs_quad_vote_dxil};
    ID3D12PipelineState *state;
    check("cs_6_7", ID3D12Device_CreateComputePipelineState(device, &pipeline,
            &IID_ID3D12PipelineState, (void **)&state));
    ID3D12Resource *src = make_buffer(device, D3D12_HEAP_TYPE_UPLOAD, 16, D3D12_RESOURCE_STATE_GENERIC_READ);
    ID3D12Resource *dest = make_buffer(device, D3D12_HEAP_TYPE_DEFAULT, 64, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
    ID3D12Resource *result = make_buffer(device, D3D12_HEAP_TYPE_READBACK, 64, D3D12_RESOURCE_STATE_COPY_DEST);
    UINT *mapped;
    D3D12_RANGE empty = {0};
    check("uploadMap", ID3D12Resource_Map(src, 0, &empty, (void **)&mapped));
    // All lanes active, only the second one true. Any=1 and All=0 in both branches.
    mapped[0] = 1; mapped[1] = 3; mapped[2] = 1; mapped[3] = 1;
    ID3D12Resource_Unmap(src, 0, NULL);

    ID3D12CommandAllocator *alloc;
    ID3D12GraphicsCommandList *list;
    check("allocator", ID3D12Device_CreateCommandAllocator(device, D3D12_COMMAND_LIST_TYPE_DIRECT,
            &IID_ID3D12CommandAllocator, (void **)&alloc));
    check("commandList", ID3D12Device_CreateCommandList(device, 0, D3D12_COMMAND_LIST_TYPE_DIRECT,
            alloc, state, &IID_ID3D12GraphicsCommandList, (void **)&list));
    ID3D12GraphicsCommandList_SetComputeRootSignature(list, root);
    ID3D12GraphicsCommandList_SetComputeRootShaderResourceView(list, 0, ID3D12Resource_GetGPUVirtualAddress(src));
    ID3D12GraphicsCommandList_SetComputeRootUnorderedAccessView(list, 1, ID3D12Resource_GetGPUVirtualAddress(dest));
    ID3D12GraphicsCommandList_Dispatch(list, 1, 1, 1);
    D3D12_RESOURCE_BARRIER barrier = {
        .Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION,
        .Transition = {.pResource = dest, .StateBefore = D3D12_RESOURCE_STATE_UNORDERED_ACCESS,
                       .StateAfter = D3D12_RESOURCE_STATE_COPY_SOURCE}
    };
    ID3D12GraphicsCommandList_ResourceBarrier(list, 1, &barrier);
    ID3D12GraphicsCommandList_CopyResource(list, result, dest);
    check("close", ID3D12GraphicsCommandList_Close(list));
    ID3D12CommandList *commands[] = {(ID3D12CommandList *)list};
    ID3D12CommandQueue_ExecuteCommandLists(queue, 1, commands);
    check("dispatchSignal", ID3D12CommandQueue_Signal(queue, fence, 2));
    check("dispatchEvent", ID3D12Fence_SetEventOnCompletion(fence, 2, event));
    if (WaitForSingleObject(event, 10000) != WAIT_OBJECT_0 || ID3D12Fence_GetCompletedValue(fence) != 2)
        check("dispatchTimeout", E_FAIL);
    check("readbackMap", ID3D12Resource_Map(result, 0, NULL, (void **)&mapped));
    for (UINT i = 0; i < 16; ++i)
        if (mapped[i] != 1 - i % 2) check("quadVoteMismatch", E_FAIL);
    line("quadVote=pass");
    ID3D12Resource_Unmap(result, 0, &empty);
    ID3D12GraphicsCommandList_Release(list);
    ID3D12CommandAllocator_Release(alloc);
    ID3D12Resource_Release(result);
    ID3D12Resource_Release(dest);
    ID3D12Resource_Release(src);
    ID3D12PipelineState_Release(state);
    ID3D12RootSignature_Release(root);
}
