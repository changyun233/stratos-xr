#include <assert.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vulkan/vulkan_core.h>

typedef FILE *HANDLE;
typedef unsigned long DWORD;
#define MAX_PATH 260
#define GENERIC_WRITE 1
#define FILE_SHARE_READ 2
#define CREATE_NEW 4
#define FILE_ATTRIBUTE_NORMAL 0
#define INVALID_HANDLE_VALUE ((HANDLE)(uintptr_t)1)
#define ARRAY_SIZE(a) (sizeof(a) / sizeof(*(a)))
#define VK_CALL(proc) ((void)vk_procs, mock_##proc)
#define WARN(...) fprintf(stderr, __VA_ARGS__)
#define vkd3d_calloc calloc
#define vkd3d_free free

static uint64_t clock_ns, completed;
static unsigned int reset_calls, stamp_calls, result_calls, destruction_calls, unavailable_reads;
static bool fail_query_pool, fail_counter;
static const char *destination;

struct vkd3d_vk_device_procs { int unused; };
struct d3d12_device
{
    struct vkd3d_vk_device_procs vk_procs;
    VkDevice vk_device;
    struct { VkPhysicalDeviceLimits device_limits; } vk_info;
};
struct vkd3d_queue
{
    uint32_t vk_family_index, timestamp_bits;
    VkSemaphore submission_timeline;
    struct window_gpu_queue_trace *window_gpu_queue_retired;
};
struct d3d12_command_queue
{
    struct d3d12_device *device;
    struct vkd3d_queue *vkd3d_queue;
    bool window_gpu_queue_enabled;
    struct window_gpu_queue_trace *window_gpu_queue;
    uint64_t last_submission_timeline_value;
};

static uint64_t vkd3d_get_current_time_ns(void)
{
    return clock_ns;
}

static DWORD GetCurrentProcessId(void)
{
    return 1;
}

static HANDLE CreateFileA(const char *path, DWORD access, DWORD share, const void *security,
        DWORD creation, DWORD attributes, HANDLE template)
{
    assert(!strcmp(path, "C:\\stratos-xr\\window-gpu-queue-1-17-4.csv"));
    assert(access == GENERIC_WRITE && share == FILE_SHARE_READ && !security && creation == CREATE_NEW);
    assert(attributes == FILE_ATTRIBUTE_NORMAL && !template);
    return fopen(destination, "wb");
}

static bool WriteFile(HANDLE file, const char *data, DWORD bytes, DWORD *written, void *overlapped)
{
    assert(!overlapped);
    *written = fwrite(data, 1, bytes, file);
    return *written == bytes;
}

static void CloseHandle(HANDLE file)
{
    assert(fclose(file) == 0);
}

static VkResult mock_vkCreateCommandPool(VkDevice device, const VkCommandPoolCreateInfo *info,
        const VkAllocationCallbacks *allocator, VkCommandPool *pool)
{
    assert(device && !allocator && info->queueFamilyIndex == 3);
    *pool = (VkCommandPool)(uintptr_t)1;
    return VK_SUCCESS;
}

static VkResult mock_vkCreateQueryPool(VkDevice device, const VkQueryPoolCreateInfo *info,
        const VkAllocationCallbacks *allocator, VkQueryPool *pool)
{
    assert(device && !allocator && info->queryType == VK_QUERY_TYPE_TIMESTAMP);
    assert(info->queryCount == 64);
    if (fail_query_pool)
        return VK_ERROR_OUT_OF_HOST_MEMORY;
    *pool = (VkQueryPool)(uintptr_t)2;
    return VK_SUCCESS;
}

static VkResult mock_vkAllocateCommandBuffers(VkDevice device, const VkCommandBufferAllocateInfo *info,
        VkCommandBuffer *commands)
{
    assert(device && info->commandPool && info->commandBufferCount == 64);
    for (unsigned int i = 0; i < info->commandBufferCount; ++i)
        commands[i] = (VkCommandBuffer)(uintptr_t)(i + 100);
    return VK_SUCCESS;
}

static VkResult mock_vkBeginCommandBuffer(VkCommandBuffer cmd, const VkCommandBufferBeginInfo *info)
{
    assert(cmd && !info->flags);
    return VK_SUCCESS;
}

static VkResult mock_vkEndCommandBuffer(VkCommandBuffer cmd)
{
    assert(cmd);
    return VK_SUCCESS;
}

static void mock_vkCmdResetQueryPool(VkCommandBuffer cmd, VkQueryPool pool, uint32_t query, uint32_t count)
{
    assert(cmd && pool && query % 2 == 0 && count == 2);
    ++reset_calls;
}

static void mock_vkCmdWriteTimestamp2(VkCommandBuffer cmd, VkPipelineStageFlags2 stage, VkQueryPool pool, uint32_t query)
{
    assert(cmd && pool);
    assert(stage == (query % 2 ? VK_PIPELINE_STAGE_2_BOTTOM_OF_PIPE_BIT : VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT));
    ++stamp_calls;
}

static VkResult mock_vkGetSemaphoreCounterValue(VkDevice device, VkSemaphore sem, uint64_t *value)
{
    assert(device && sem);
    if (fail_counter)
    {
        *value = UINT64_MAX; /* Undefined on failure, and cannot prove completion. */
        return VK_ERROR_OUT_OF_HOST_MEMORY;
    }
    *value = completed;
    return VK_SUCCESS;
}

static VkResult mock_vkGetQueryPoolResults(VkDevice device, VkQueryPool pool, uint32_t first, uint32_t count,
        size_t size, void *results, VkDeviceSize stride, VkQueryResultFlags flags)
{
    uint64_t *values = results;

    assert(device && pool && (first % 2 == 0) && count == 2 && completed >= 42);
    assert(size == 32 && stride == 16 && flags == (VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WITH_AVAILABILITY_BIT));
    values[0] = UINT32_MAX - 50;
    values[1] = 1;
    values[2] = 128;
    values[3] = 1;
    ++result_calls;
    if (unavailable_reads)
    {
        --unavailable_reads;
        values[3] = 0;
        return unavailable_reads ? VK_NOT_READY : VK_SUCCESS;
    }
    return VK_SUCCESS;
}

static void mock_vkDestroyCommandPool(VkDevice device, VkCommandPool pool, const VkAllocationCallbacks *allocator)
{
    assert(device && !allocator);
    destruction_calls += !!pool;
}

static void mock_vkDestroyQueryPool(VkDevice device, VkQueryPool pool, const VkAllocationCallbacks *allocator)
{
    assert(device && !allocator);
    destruction_calls += !!pool;
}

#define _WIN32 1
#include "window_gpu_queue.inc"
#undef _WIN32

int main(int argc, char **argv)
{
    struct d3d12_device device = {.vk_device = (VkDevice)(uintptr_t)1};
    struct vkd3d_queue physical = {3, 32, (VkSemaphore)(uintptr_t)1, NULL};
    struct d3d12_command_queue queue = {&device, &physical, true, NULL};
    struct d3d12_command_queue failed = queue;
    VkCommandBufferSubmitInfo application = {.commandBuffer = (VkCommandBuffer)(uintptr_t)5};
    VkSemaphoreSubmitInfo wait = {.semaphore = (VkSemaphore)(uintptr_t)7, .value = 9};
    VkSemaphoreSubmitInfo signal = {.semaphore = physical.submission_timeline, .value = 42};
    VkSubmitInfo2 original = {.pWaitSemaphoreInfos = &wait, .waitSemaphoreInfoCount = 1,
            .pSignalSemaphoreInfos = &signal, .signalSemaphoreInfoCount = 1,
            .pCommandBufferInfos = &application, .commandBufferInfoCount = 1};
    VkSubmitInfo2 submit = original;
    struct window_gpu_queue_trace overloaded = {.frame = 1};
    struct window_gpu_queue_slot full[WINDOW_GPU_QUEUE_SLOTS];
    uint64_t duration;
    unsigned int slot;

    assert(argc == 2);
    destination = argv[1];
    device.vk_info.device_limits.timestampPeriod = 2.0f;

    assert(window_gpu_queue_duration(UINT64_MAX - 1, 1, 64, 2, 7, &duration) && duration == 6);
    assert(!window_gpu_queue_duration(40, 41, 0, 1, 6, &duration));
    assert(!window_gpu_queue_duration(40, 41, 12, 1, 4096, &duration));
    assert(!window_gpu_queue_duration(40, 41, 12, 2, 1, &duration));
    assert(!window_gpu_queue_duration(50, 40, 64, 1, 10, &duration));
    for (unsigned int i = 0; i < ARRAY_SIZE(full); ++i)
    {
        full[i].timeline = i + 1;
        overloaded.slots[i].timeline = i + 1;
    }
    assert(window_gpu_queue_free_slot(full) == WINDOW_GPU_QUEUE_SLOTS);
    assert(window_gpu_queue_wrap(&overloaded, &submit, false) == WINDOW_GPU_QUEUE_SLOTS);
    assert(overloaded.attempts == 1 && !overloaded.submitted);
    assert(submit.pCommandBufferInfos == original.pCommandBufferInfos && submit.commandBufferInfoCount == 1);
    assert(!window_gpu_queue_slot_ready(&full[1], 1));
    assert(window_gpu_queue_slot_ready(&full[1], 2));
    full[1].timeline = 0;
    assert(window_gpu_queue_free_slot(full) == 1);

    fail_query_pool = true;
    vkd3d_window_gpu_queue_present(&failed, 17, 4, 1, true, true);
    assert(!failed.window_gpu_queue_enabled && !failed.window_gpu_queue && destruction_calls == 1);
    fail_query_pool = false;

    vkd3d_window_gpu_queue_present(&queue, 17, 4, 1, false, true);
    assert(!queue.window_gpu_queue);
    clock_ns = 100000000;
    vkd3d_window_gpu_queue_present(&queue, 17, 4, 1, true, true);
    assert(queue.window_gpu_queue && reset_calls == 32 && stamp_calls == 64);
    assert(window_gpu_queue_wrap(queue.window_gpu_queue, &submit, true) == WINDOW_GPU_QUEUE_SLOTS);
    assert(submit.pCommandBufferInfos == original.pCommandBufferInfos);
    slot = window_gpu_queue_wrap(queue.window_gpu_queue, &submit, false);
    assert(slot == 0 && submit.commandBufferInfoCount == 3);
    assert(submit.pCommandBufferInfos[1].commandBuffer == application.commandBuffer);
    assert(submit.pWaitSemaphoreInfos == &wait && submit.waitSemaphoreInfoCount == 1);
    assert(submit.pSignalSemaphoreInfos == &signal && submit.signalSemaphoreInfoCount == 1);
    window_gpu_queue_record(queue.window_gpu_queue, slot, VK_SUCCESS, 42);
    assert(window_gpu_queue_free_slot(queue.window_gpu_queue->slots) == 1);
    clock_ns = 110000000;
    vkd3d_window_gpu_queue_present(&queue, 17, 4, 2, true, true);
    assert(result_calls == 0 && queue.window_gpu_queue->pending == 1);
    completed = 42;
    unavailable_reads = 1;
    clock_ns = 125000000;
    vkd3d_window_gpu_queue_present(&queue, 17, 4, 3, true, true);
    assert(result_calls == 1 && queue.window_gpu_queue->pending == 1);
    assert(window_gpu_queue_free_slot(queue.window_gpu_queue->slots) == 1);
    clock_ns = 130000000;
    vkd3d_window_gpu_queue_present(&queue, 17, 4, 4, true, true);
    assert(result_calls == 2 && !queue.window_gpu_queue->pending);
    assert(window_gpu_queue_free_slot(queue.window_gpu_queue->slots) == 0);
    vkd3d_window_gpu_queue_present(&queue, 18, 4, 1, true, true);
    assert(queue.window_gpu_queue->stopped);
    window_gpu_queue_cleanup(&queue, VK_SUCCESS);
    assert(!queue.window_gpu_queue && destruction_calls == 3);

    /* Leave the second timestamp unavailable twice. Both reads must omit the
     * result, then the timeline-complete slot becomes reusable. */
    struct window_gpu_queue_trace readback = {
        .pending = 1, .queries = (VkQueryPool)(uintptr_t)2,
        .slots = {{.timeline = 42, .frame_start_ns = 1, .frame = 1}},
    };
    unavailable_reads = 2;
    assert(window_gpu_queue_collect(&queue, &readback) == VK_SUCCESS);
    assert(readback.pending == 1 && readback.slots[0].timeline == 42);
    assert(window_gpu_queue_collect(&queue, &readback) == VK_SUCCESS);
    assert(!readback.pending && !readback.slots[0].timeline && !readback.retried_slots);

    for (unsigned int drained = 0; drained < 2; ++drained)
    {
        struct window_gpu_queue_trace *uncertain = calloc(1, sizeof(*uncertain));
        assert(uncertain);
        uncertain->pool = (VkCommandPool)(uintptr_t)1;
        uncertain->queries = (VkQueryPool)(uintptr_t)2;
        uncertain->slots[0].timeline = 57;
        uncertain->pending = 1;
        queue.window_gpu_queue = uncertain;
        fail_counter = true;
        window_gpu_queue_cleanup(&queue, VK_TIMEOUT);
        assert(queue.window_gpu_queue == uncertain && destruction_calls == 3);
        window_gpu_queue_retire(&physical, &queue);
        assert(!queue.window_gpu_queue && physical.window_gpu_queue_retired == uncertain);
        window_gpu_queue_release_retired(&physical, &device, drained);
        assert(!physical.window_gpu_queue_retired && destruction_calls == 3 + 2 * drained);
    }
    printf("diagnostic_state_bytes=%zu\n", sizeof(struct window_gpu_queue_trace));
    return 0;
}
