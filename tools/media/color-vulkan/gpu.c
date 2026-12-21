/* Android API 28, Vulkan 1.0. Synchronous conversion with one frame in flight. */
#include "gpu.h"

#include <stdbool.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <vulkan/vulkan.h>

#include "shader.h"

enum {
    WIDTH = STRATOS_GPU_WIDTH, HEIGHT = STRATOS_GPU_HEIGHT,
    LUMA_BYTES = WIDTH * HEIGHT, INPUT_BYTES = LUMA_BYTES * 3 / 2,
    BGRA_ROW_BYTES = WIDTH * 4, OUTPUT_BYTES = BGRA_ROW_BYTES * HEIGHT,
};

typedef struct {
    VkBuffer buffer;
    VkDeviceMemory memory;
    VkDeviceSize allocation_size;
    VkMemoryPropertyFlags properties;
    void *mapped;
} Buffer;

struct StratosGpu {
    VkInstance instance;
    VkPhysicalDevice physical;
    VkPhysicalDeviceProperties props;
    uint32_t family;
    VkDevice device;
    VkQueue queue;
    Buffer src, dst;
    VkDescriptorSetLayout set_layout;
    VkDescriptorPool pool;
    VkPipelineLayout layout;
    VkPipeline pipeline;
    VkCommandPool commands;
    VkCommandBuffer cmd;
    VkFence fence;
    atomic_bool busy;
    bool failed, pending;
#ifdef STRATOS_GPU_BENCH
    uint32_t timestamp_bits;
    VkQueryPool queries;
    bool query_ready;
    StratosGpuProbeClock clock;
    void *clock_user;
#endif
};

/* Stop creating contexts if the driver leaves a timed-out submission active. */
static atomic_bool quarantined = false;

#define VK_TRY(expr) do { if ((expr) != VK_SUCCESS) return 0; } while (0)

static int select_device(StratosGpu *g)
{
#ifdef STRATOS_GPU_BENCH
    const char *name = "Stratos color bench";
#else
    const char *name = "Stratos color conversion";
#endif
    const VkApplicationInfo app = {.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
        .pApplicationName = name, .apiVersion = VK_API_VERSION_1_0};
    const VkInstanceCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
        .pApplicationInfo = &app};
    VK_TRY(vkCreateInstance(&ci, NULL, &g->instance));
    uint32_t count = 0;
    VK_TRY(vkEnumeratePhysicalDevices(g->instance, &count, NULL));
    if (!count || count > 64) return 0;
    VkPhysicalDevice devices[64];
    VK_TRY(vkEnumeratePhysicalDevices(g->instance, &count, devices));
    for (uint32_t i = 0; i < count; ++i) {
        VkPhysicalDeviceProperties props;
        vkGetPhysicalDeviceProperties(devices[i], &props);
        if (props.vendorID != 0x5143 || props.deviceType != VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ||
            (!strstr(props.deviceName, "Adreno") && !strstr(props.deviceName, "Turnip"))) continue;
        uint32_t queues = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &queues, NULL);
        if (!queues || queues > 64) continue;
        VkQueueFamilyProperties families[64];
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &queues, families);
        for (uint32_t j = 0; j < queues; ++j) {
            if (!(families[j].queueFlags & VK_QUEUE_COMPUTE_BIT) || !families[j].queueCount) continue;
            g->physical = devices[i];
            g->props = props;
            g->family = j;
#ifdef STRATOS_GPU_BENCH
            g->timestamp_bits = families[j].timestampValidBits;
#endif
            return 1;
        }
    }
    return 0;
}

static int allocate_buffer(StratosGpu *g, Buffer *b, VkDeviceSize size)
{
    const VkBufferCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = size,
        .usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, .sharingMode = VK_SHARING_MODE_EXCLUSIVE};
    VK_TRY(vkCreateBuffer(g->device, &ci, NULL, &b->buffer));
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(g->device, b->buffer, &req);
    VkPhysicalDeviceMemoryProperties mem;
    vkGetPhysicalDeviceMemoryProperties(g->physical, &mem);
    int best = -1;
    uint32_t index = 0;
    for (uint32_t i = 0; i < mem.memoryTypeCount; ++i) {
        VkMemoryPropertyFlags flags = mem.memoryTypes[i].propertyFlags;
        if (!(req.memoryTypeBits & (1u << i)) || !(flags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT)) continue;
        int score = 4 * !!(flags & VK_MEMORY_PROPERTY_HOST_CACHED_BIT) +
                    2 * !!(flags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) + !!(flags & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
        if (score > best) {
            best = score;
            index = i;
            b->properties = flags;
        }
    }
    if (best < 0 || req.size > size + 16 * 1024 * 1024) return 0;
    b->allocation_size = req.size;
    const VkMemoryAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
        .allocationSize = req.size, .memoryTypeIndex = index};
    VK_TRY(vkAllocateMemory(g->device, &ai, NULL, &b->memory));
    VK_TRY(vkBindBufferMemory(g->device, b->buffer, b->memory, 0));
    VK_TRY(vkMapMemory(g->device, b->memory, 0, VK_WHOLE_SIZE, 0, &b->mapped));
    return 1;
}

static int create_pipeline(StratosGpu *g, VkDescriptorSet *set)
{
    VkDescriptorSetLayoutBinding bindings[2];
    for (unsigned i = 0; i < 2; ++i)
        bindings[i] = (VkDescriptorSetLayoutBinding){.binding = i,
            .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
            .descriptorCount = 1, .stageFlags = VK_SHADER_STAGE_COMPUTE_BIT};
    const VkDescriptorSetLayoutCreateInfo sl = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,
        .bindingCount = 2, .pBindings = bindings};
    VK_TRY(vkCreateDescriptorSetLayout(g->device, &sl, NULL, &g->set_layout));
    const VkDescriptorPoolSize pool_size = {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 2};
    const VkDescriptorPoolCreateInfo dp = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,
        .maxSets = 1, .poolSizeCount = 1, .pPoolSizes = &pool_size};
    VK_TRY(vkCreateDescriptorPool(g->device, &dp, NULL, &g->pool));
    const VkDescriptorSetAllocateInfo sa = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,
        .descriptorPool = g->pool, .descriptorSetCount = 1, .pSetLayouts = &g->set_layout};
    VK_TRY(vkAllocateDescriptorSets(g->device, &sa, set));
    const VkDescriptorBufferInfo buffers[] = {{g->src.buffer, 0, INPUT_BYTES}, {g->dst.buffer, 0, OUTPUT_BYTES}};
    VkWriteDescriptorSet writes[2];
    for (unsigned i = 0; i < 2; ++i)
        writes[i] = (VkWriteDescriptorSet){.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstSet = *set,
            .dstBinding = i, .descriptorCount = 1, .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
            .pBufferInfo = &buffers[i]};
    vkUpdateDescriptorSets(g->device, 2, writes, 0, NULL);
    const VkPipelineLayoutCreateInfo pl = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,
        .setLayoutCount = 1, .pSetLayouts = &g->set_layout};
    VK_TRY(vkCreatePipelineLayout(g->device, &pl, NULL, &g->layout));
    VkShaderModule module;
    const VkShaderModuleCreateInfo sm = {.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,
        .codeSize = sizeof(shader), .pCode = shader};
    VK_TRY(vkCreateShaderModule(g->device, &sm, NULL, &module));
    const VkComputePipelineCreateInfo pc = {.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
        .stage = {.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
                  .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = module, .pName = "main"},
        .layout = g->layout};
    VkResult result = vkCreateComputePipelines(g->device, VK_NULL_HANDLE, 1, &pc, NULL, &g->pipeline);
    vkDestroyShaderModule(g->device, module, NULL);
    return result == VK_SUCCESS;
}

static int record(StratosGpu *g, VkDescriptorSet set)
{
    const VkCommandPoolCreateInfo pool = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
        .queueFamilyIndex = g->family};
    VK_TRY(vkCreateCommandPool(g->device, &pool, NULL, &g->commands));
    const VkCommandBufferAllocateInfo alloc = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
        .commandPool = g->commands, .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1};
    VK_TRY(vkAllocateCommandBuffers(g->device, &alloc, &g->cmd));
    const VkCommandBufferBeginInfo begin = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    VK_TRY(vkBeginCommandBuffer(g->cmd, &begin));
    VkMemoryBarrier barrier = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER,
        .srcAccessMask = VK_ACCESS_HOST_WRITE_BIT, .dstAccessMask = VK_ACCESS_SHADER_READ_BIT};
    vkCmdPipelineBarrier(g->cmd, VK_PIPELINE_STAGE_HOST_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                         0, 1, &barrier, 0, NULL, 0, NULL);
    vkCmdBindPipeline(g->cmd, VK_PIPELINE_BIND_POINT_COMPUTE, g->pipeline);
    vkCmdBindDescriptorSets(g->cmd, VK_PIPELINE_BIND_POINT_COMPUTE, g->layout, 0, 1, &set, 0, NULL);
#ifdef STRATOS_GPU_BENCH
    if (g->queries) {
        vkCmdResetQueryPool(g->cmd, g->queries, 0, 2);
        vkCmdWriteTimestamp(g->cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, g->queries, 0);
    }
#endif
    vkCmdDispatch(g->cmd, WIDTH / 4 / 16, HEIGHT / 8, 1);
#ifdef STRATOS_GPU_BENCH
    if (g->queries) vkCmdWriteTimestamp(g->cmd, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, g->queries, 1);
#endif
    barrier.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
    barrier.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
    vkCmdPipelineBarrier(g->cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                         0, 1, &barrier, 0, NULL, 0, NULL);
    return vkEndCommandBuffer(g->cmd) == VK_SUCCESS;
}

static int initialize(StratosGpu *g)
{
    if (!select_device(g) || g->props.limits.maxStorageBufferRange < OUTPUT_BYTES) return 0;
    const float priority = 1.0f;
    const VkDeviceQueueCreateInfo queue = {.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
        .queueFamilyIndex = g->family, .queueCount = 1, .pQueuePriorities = &priority};
    const VkDeviceCreateInfo device = {.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
        .queueCreateInfoCount = 1, .pQueueCreateInfos = &queue};
    VK_TRY(vkCreateDevice(g->physical, &device, NULL, &g->device));
    vkGetDeviceQueue(g->device, g->family, 0, &g->queue);
    VkDescriptorSet set;
    if (!allocate_buffer(g, &g->src, INPUT_BYTES) || !allocate_buffer(g, &g->dst, OUTPUT_BYTES) ||
        !create_pipeline(g, &set)) return 0;
#ifdef STRATOS_GPU_BENCH
    if (g->timestamp_bits) {
        const VkQueryPoolCreateInfo query = {.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO,
            .queryType = VK_QUERY_TYPE_TIMESTAMP, .queryCount = 2};
        VK_TRY(vkCreateQueryPool(g->device, &query, NULL, &g->queries));
    }
#endif
    const VkFenceCreateInfo fence = {.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    VK_TRY(vkCreateFence(g->device, &fence, NULL, &g->fence));
    return record(g, set);
}

StratosGpu *stratos_gpu_new(void)
{
    if (atomic_load(&quarantined)) return NULL;
    StratosGpu *g = calloc(1, sizeof(*g));
    if (!g) return NULL;
    atomic_init(&g->busy, false);
    if (initialize(g) && !atomic_load(&quarantined)) return g;
    stratos_gpu_free(g);
    return NULL;
}

static void free_buffer(VkDevice device, Buffer *buffer)
{
    if (buffer->mapped) vkUnmapMemory(device, buffer->memory);
    vkDestroyBuffer(device, buffer->buffer, NULL);
    vkFreeMemory(device, buffer->memory, NULL);
}

static bool submission_ended(VkResult status)
{
    return status == VK_SUCCESS || status == VK_ERROR_DEVICE_LOST;
}

void stratos_gpu_free(StratosGpu *g)
{
    if (!g) return;
    if (g->pending) {
        const VkResult status = vkWaitForFences(g->device, 1, &g->fence, VK_TRUE, UINT64_C(1000000000));
        if (!submission_ended(status)) {
            /* Vulkan still owns the submission. Keep its objects and mappings
             * alive until process teardown and prevent retries from allocating more. */
            atomic_store(&quarantined, true);
            free(g);
            return;
        }
    }
    if (g->device) {
        vkDestroyCommandPool(g->device, g->commands, NULL);
#ifdef STRATOS_GPU_BENCH
        vkDestroyQueryPool(g->device, g->queries, NULL);
#endif
        vkDestroyFence(g->device, g->fence, NULL);
        vkDestroyPipeline(g->device, g->pipeline, NULL);
        vkDestroyPipelineLayout(g->device, g->layout, NULL);
        vkDestroyDescriptorPool(g->device, g->pool, NULL);
        vkDestroyDescriptorSetLayout(g->device, g->set_layout, NULL);
        free_buffer(g->device, &g->src);
        free_buffer(g->device, &g->dst);
        vkDestroyDevice(g->device, NULL);
    }
    if (g->instance) vkDestroyInstance(g->instance, NULL);
    free(g);
}

static int valid_stride(int stride, int bytes, size_t rows)
{
    return stride >= bytes && (size_t)stride <= ((size_t)PTRDIFF_MAX - bytes) / (rows - 1);
}

static void copy_plane(uint8_t *dst, size_t ds, const uint8_t *src, size_t ss,
                       size_t bytes, size_t rows)
{
    if (ds == bytes && ss == bytes) {
        memcpy(dst, src, bytes * rows);
        return;
    }
    for (size_t row = 0; row < rows; ++row)
        memcpy(dst + row * ds, src + row * ss, bytes);
}

static VkResult sync_cache(StratosGpu *g, const Buffer *b, bool flush)
{
    if (b->properties & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT) return VK_SUCCESS;
    const VkMappedMemoryRange range = {.sType = VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE,
        .memory = b->memory, .offset = 0, .size = VK_WHOLE_SIZE};
    if (flush) return vkFlushMappedMemoryRanges(g->device, 1, &range);
    return vkInvalidateMappedMemoryRanges(g->device, 1, &range);
}

#ifdef STRATOS_GPU_BENCH
static void measure(StratosGpu *g, StratosGpuBoundary boundary)
{
    if (g->clock) g->clock(g->clock_user, boundary);
}
#endif

static int convert_frame(StratosGpu *g, const uint8_t *y, int ys, const uint8_t *uv, int uvs,
                         uint8_t *bgra, int bs)
{
#ifdef STRATOS_GPU_BENCH
    g->query_ready = false;
    measure(g, STRATOS_GPU_UPLOAD);
#endif
    uint8_t *input = g->src.mapped;
    copy_plane(input, WIDTH, y, ys, WIDTH, HEIGHT);
    copy_plane(input + LUMA_BYTES, WIDTH, uv, uvs, WIDTH, HEIGHT / 2);
    VK_TRY(sync_cache(g, &g->src, true));
#ifdef STRATOS_GPU_BENCH
    measure(g, STRATOS_GPU_SUBMIT);
#endif
    const VkSubmitInfo submit = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO,
        .commandBufferCount = 1, .pCommandBuffers = &g->cmd};
    VK_TRY(vkResetFences(g->device, 1, &g->fence));
    /* A submit error leaves the batch unsubmitted or reports device loss. */
    VK_TRY(vkQueueSubmit(g->queue, 1, &submit, g->fence));
    g->pending = true;
    const VkResult status = vkWaitForFences(g->device, 1, &g->fence, VK_TRUE, UINT64_C(10000000000));
    if (submission_ended(status)) g->pending = false;
    if (status != VK_SUCCESS) return 0;
#ifdef STRATOS_GPU_BENCH
    measure(g, STRATOS_GPU_READBACK);
#endif
    VK_TRY(sync_cache(g, &g->dst, false));
    copy_plane(bgra, bs, g->dst.mapped, BGRA_ROW_BYTES, BGRA_ROW_BYTES, HEIGHT);
#ifdef STRATOS_GPU_BENCH
    measure(g, STRATOS_GPU_COMPLETE);
    g->query_ready = true;
#endif
    return 1;
}

int stratos_gpu_convert(StratosGpu *g, const uint8_t *y, int ys, const uint8_t *uv, int uvs,
                        uint8_t *bgra, int bs)
{
    if (!g || !y || !uv || !bgra || !valid_stride(ys, WIDTH, HEIGHT) ||
        !valid_stride(uvs, WIDTH, HEIGHT / 2) || !valid_stride(bs, BGRA_ROW_BYTES, HEIGHT)) return 0;
    if (atomic_exchange_explicit(&g->busy, true, memory_order_acquire)) return 0;
    int result = !g->failed && convert_frame(g, y, ys, uv, uvs, bgra, bs);
    if (!result) g->failed = true;
    atomic_store_explicit(&g->busy, false, memory_order_release);
    return result;
}

#ifdef STRATOS_GPU_BENCH
StratosGpuProbeInfo stratos_gpu_probe_info(const StratosGpu *g)
{
    return (StratosGpuProbeInfo){.properties = g->props, .family = g->family,
        .timestamp_bits = g->timestamp_bits, .src_memory_flags = g->src.properties,
        .dst_memory_flags = g->dst.properties,
        .allocation_bytes = g->src.allocation_size + g->dst.allocation_size};
}

void stratos_gpu_probe_clock(StratosGpu *g, StratosGpuProbeClock clock, void *user)
{
    g->clock = clock;
    g->clock_user = user;
}

int stratos_gpu_probe_dispatch_ns(StratosGpu *g, double *ns)
{
    if (!g->queries || !g->query_ready) return 0;
    uint64_t ticks[2];
    VK_TRY(vkGetQueryPoolResults(g->device, g->queries, 0, 2, sizeof(ticks), ticks, sizeof(ticks[0]),
                                VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WAIT_BIT));
    uint64_t mask = UINT64_MAX >> (64 - g->timestamp_bits);
    *ns = (double)((ticks[1] - ticks[0]) & mask) * g->props.limits.timestampPeriod;
    return 1;
}
#endif
