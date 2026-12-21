/* Android API 28, Vulkan 1.0. Private synthetic raw planes, one frame in flight. */
#define _POSIX_C_SOURCE 200809L
#include <vulkan/vulkan.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include "../color-speed/kernel.h"
#include "fixture.h"
#include "shader.h"

enum { INPUT_BYTES = N * 3 / 2, OUTPUT_BYTES = 4 * N };
typedef struct {
    VkBuffer buffer;
    VkDeviceMemory memory;
    VkDeviceSize allocation_size;
    VkMemoryPropertyFlags properties;
    void *mapped;
} Buffer;
typedef struct {
    VkInstance instance;
    VkPhysicalDevice physical;
    VkPhysicalDeviceProperties props;
    uint32_t family, timestamp_bits;
    VkDevice device;
    VkQueue queue;
    Buffer src, dst;
    VkDescriptorSetLayout set_layout;
    VkDescriptorPool pool;
    VkPipelineLayout layout;
    VkPipeline pipeline;
    VkCommandPool commands;
    VkCommandBuffer cmd;
    VkQueryPool queries;
    VkFence fence;
} Gpu;

static void fail(const char *what)
{
    fprintf(stderr, "FAIL %s\n", what);
    exit(2);
}
#define VK_OK(expr) do { VkResult r_ = (expr); if (r_ != VK_SUCCESS) { \
    fprintf(stderr,"FAIL %s VkResult=%d\n", #expr, (int)r_); exit(2); } } while (0)

static void select_device(Gpu *g)
{
    const VkApplicationInfo app = {.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
        .pApplicationName = "Stratos color bench", .apiVersion = VK_API_VERSION_1_0};
    const VkInstanceCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo = &app};
    VK_OK(vkCreateInstance(&ci, NULL, &g->instance));
    uint32_t count = 0;
    VK_OK(vkEnumeratePhysicalDevices(g->instance, &count, NULL));
    if (!count || count > 64) fail("No supported GPU inventory");
    VkPhysicalDevice devices[64];
    VK_OK(vkEnumeratePhysicalDevices(g->instance, &count, devices));
    for (uint32_t i = 0; i < count; ++i) {
        VkPhysicalDeviceProperties p;
        vkGetPhysicalDeviceProperties(devices[i], &p);
        /* This probe targets Qualcomm silicon only, and never tries another
         * compute implementation if selection, pipeline creation or submit fails. */
        if (p.vendorID != 0x5143 || p.deviceType != VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ||
            (!strstr(p.deviceName, "Adreno") && !strstr(p.deviceName, "Turnip"))) continue;
        uint32_t queues = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &queues, NULL);
        if (!queues || queues > 64) continue;
        VkQueueFamilyProperties families[64];
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &queues, families);
        for (uint32_t j = 0; j < queues; ++j) {
            if (!(families[j].queueFlags & VK_QUEUE_COMPUTE_BIT) || !families[j].queueCount) continue;
            g->physical = devices[i];
            g->props = p;
            g->family = j;
            g->timestamp_bits = families[j].timestampValidBits;
            return;
        }
    }
    fail("Qualcomm Adreno integrated hardware GPU required");
}

static void allocate_buffer(Gpu *g, Buffer *b, VkDeviceSize size)
{
    const VkBufferCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = size,
        .usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, .sharingMode = VK_SHARING_MODE_EXCLUSIVE};
    VK_OK(vkCreateBuffer(g->device, &ci, NULL, &b->buffer));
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
        if (score > best) { best = score; index = i; b->properties = flags; }
    }
    if (best < 0 || req.size > size + 16 * 1024 * 1024) fail("No suitable bounded, mappable storage memory");
    b->allocation_size = req.size;
    VkMemoryAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
        .allocationSize = req.size, .memoryTypeIndex = index};
    VK_OK(vkAllocateMemory(g->device, &ai, NULL, &b->memory));
    VK_OK(vkBindBufferMemory(g->device, b->buffer, b->memory, 0));
    VK_OK(vkMapMemory(g->device, b->memory, 0, VK_WHOLE_SIZE, 0, &b->mapped));
}

static void create_pipeline(Gpu *g, VkDescriptorSet *set)
{
    VkDescriptorSetLayoutBinding bindings[2] = {{0}};
    for (unsigned i = 0; i < 2; ++i)
        bindings[i] = (VkDescriptorSetLayoutBinding){.binding=i, .descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
            .descriptorCount=1, .stageFlags=VK_SHADER_STAGE_COMPUTE_BIT};
    const VkDescriptorSetLayoutCreateInfo sl = {.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,
        .bindingCount=2, .pBindings=bindings};
    VK_OK(vkCreateDescriptorSetLayout(g->device, &sl, NULL, &g->set_layout));
    const VkDescriptorPoolSize pool_size = {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 2};
    const VkDescriptorPoolCreateInfo dp = {.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,
        .maxSets=1, .poolSizeCount=1, .pPoolSizes=&pool_size};
    VK_OK(vkCreateDescriptorPool(g->device, &dp, NULL, &g->pool));
    const VkDescriptorSetAllocateInfo sa = {.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,
        .descriptorPool=g->pool, .descriptorSetCount=1, .pSetLayouts=&g->set_layout};
    VK_OK(vkAllocateDescriptorSets(g->device, &sa, set));
    const VkDescriptorBufferInfo buffers[] = {{g->src.buffer,0,INPUT_BYTES}, {g->dst.buffer,0,OUTPUT_BYTES}};
    VkWriteDescriptorSet writes[2];
    for (unsigned i=0; i<2; ++i)
        writes[i] = (VkWriteDescriptorSet){.sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstSet=*set,
            .dstBinding=i, .descriptorCount=1, .descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, .pBufferInfo=&buffers[i]};
    vkUpdateDescriptorSets(g->device, 2, writes, 0, NULL);
    const VkPipelineLayoutCreateInfo pl = {.sType=VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,
        .setLayoutCount=1, .pSetLayouts=&g->set_layout};
    VK_OK(vkCreatePipelineLayout(g->device, &pl, NULL, &g->layout));
    VkShaderModule module;
    const VkShaderModuleCreateInfo sm = {.sType=VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,
        .codeSize=sizeof(shader), .pCode=shader};
    VK_OK(vkCreateShaderModule(g->device, &sm, NULL, &module));
    const VkComputePipelineCreateInfo pc = {.sType=VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
        .stage={.sType=VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, .stage=VK_SHADER_STAGE_COMPUTE_BIT,
                .module=module, .pName="main"}, .layout=g->layout};
    VK_OK(vkCreateComputePipelines(g->device, VK_NULL_HANDLE, 1, &pc, NULL, &g->pipeline));
    vkDestroyShaderModule(g->device, module, NULL);
}

static void record(Gpu *g, VkDescriptorSet set)
{
    const VkCommandPoolCreateInfo pool = {.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
        .queueFamilyIndex=g->family};
    VK_OK(vkCreateCommandPool(g->device, &pool, NULL, &g->commands));
    const VkCommandBufferAllocateInfo alloc = {.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
        .commandPool=g->commands, .level=VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount=1};
    VK_OK(vkAllocateCommandBuffers(g->device, &alloc, &g->cmd));
    const VkCommandBufferBeginInfo begin = {.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    VK_OK(vkBeginCommandBuffer(g->cmd, &begin));
    VkMemoryBarrier barrier = {.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,
        .srcAccessMask=VK_ACCESS_HOST_WRITE_BIT, .dstAccessMask=VK_ACCESS_SHADER_READ_BIT};
    vkCmdPipelineBarrier(g->cmd, VK_PIPELINE_STAGE_HOST_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                         0, 1, &barrier, 0, NULL, 0, NULL);
    vkCmdBindPipeline(g->cmd, VK_PIPELINE_BIND_POINT_COMPUTE, g->pipeline);
    vkCmdBindDescriptorSets(g->cmd, VK_PIPELINE_BIND_POINT_COMPUTE, g->layout, 0, 1, &set, 0, NULL);
    if (g->queries) {
        vkCmdResetQueryPool(g->cmd, g->queries, 0, 2);
        vkCmdWriteTimestamp(g->cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, g->queries, 0);
    }
    vkCmdDispatch(g->cmd, W / 4 / 16, H / 8, 1);
    if (g->queries) vkCmdWriteTimestamp(g->cmd, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, g->queries, 1);
    barrier.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
    barrier.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
    vkCmdPipelineBarrier(g->cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                         0, 1, &barrier, 0, NULL, 0, NULL);
    VK_OK(vkEndCommandBuffer(g->cmd));
}

static void init(Gpu *g)
{
    select_device(g);
    if (g->props.limits.maxStorageBufferRange < OUTPUT_BYTES) fail("Insufficient buffer range");
    const float priority = 1.0f;
    const VkDeviceQueueCreateInfo queue = {.sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
        .queueFamilyIndex=g->family, .queueCount=1, .pQueuePriorities=&priority};
    const VkDeviceCreateInfo device = {.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
        .queueCreateInfoCount=1, .pQueueCreateInfos=&queue};
    VK_OK(vkCreateDevice(g->physical, &device, NULL, &g->device));
    vkGetDeviceQueue(g->device, g->family, 0, &g->queue);
    allocate_buffer(g, &g->src, INPUT_BYTES);
    allocate_buffer(g, &g->dst, OUTPUT_BYTES);
    VkDescriptorSet set;
    create_pipeline(g, &set);
    if (g->timestamp_bits) {
        const VkQueryPoolCreateInfo query = {.sType=VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO,
            .queryType=VK_QUERY_TYPE_TIMESTAMP, .queryCount=2};
        VK_OK(vkCreateQueryPool(g->device, &query, NULL, &g->queries));
    }
    const VkFenceCreateInfo f = {.sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    VK_OK(vkCreateFence(g->device, &f, NULL, &g->fence));
    record(g, set);
    printf("gpu=%s vendor=0x%x device=0x%x driver=0x%x api=0x%x queue=%u timestamp_bits=%u "
           "src_memory_flags=0x%x dst_memory_flags=0x%x host_bytes=%u vk_allocation_bytes=%" PRIu64 "\n",
           g->props.deviceName, g->props.vendorID, g->props.deviceID, g->props.driverVersion, g->props.apiVersion,
           g->family, g->timestamp_bits, g->src.properties, g->dst.properties, 2u*OUTPUT_BYTES,
           (uint64_t)(g->src.allocation_size + g->dst.allocation_size));
}

static void cleanup(Gpu *g)
{
    vkDestroyCommandPool(g->device, g->commands, NULL);
    vkDestroyQueryPool(g->device, g->queries, NULL);
    vkDestroyFence(g->device, g->fence, NULL);
    vkDestroyPipeline(g->device, g->pipeline, NULL);
    vkDestroyPipelineLayout(g->device, g->layout, NULL);
    vkDestroyDescriptorPool(g->device, g->pool, NULL);
    vkDestroyDescriptorSetLayout(g->device, g->set_layout, NULL);
    Buffer *buffers[] = {&g->src, &g->dst};
    for (unsigned i = 0; i < 2; ++i) {
        vkUnmapMemory(g->device, buffers[i]->memory);
        vkDestroyBuffer(g->device, buffers[i]->buffer, NULL);
        vkFreeMemory(g->device, buffers[i]->memory, NULL);
    }
    vkDestroyDevice(g->device, NULL);
    vkDestroyInstance(g->instance, NULL);
}

typedef struct { uint64_t wall, cpu; } Time;
static uint64_t ns(clockid_t clock)
{
    struct timespec t;
    if (clock_gettime(clock, &t)) fail("clock_gettime");
    return (uint64_t)t.tv_sec * 1000000000 + (uint64_t)t.tv_nsec;
}
static Time stamp(void) { return (Time){ns(CLOCK_MONOTONIC), ns(CLOCK_PROCESS_CPUTIME_ID)}; }
static void add(Time *total, Time a, Time b) { total->cpu += b.cpu - a.cpu; total->wall += b.wall - a.wall; }

static void sync_cache(Gpu *g, Buffer *b, int flush)
{
    if (b->properties & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT) return;
    const VkMappedMemoryRange range = {.sType=VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE,
        .memory=b->memory, .offset=0, .size=VK_WHOLE_SIZE};
    if (flush) VK_OK(vkFlushMappedMemoryRanges(g->device, 1, &range));
    else VK_OK(vkInvalidateMappedMemoryRanges(g->device, 1, &range));
}

static double gpu_time(Gpu *g)
{
    uint64_t ticks[2];
    VK_OK(vkGetQueryPoolResults(g->device, g->queries, 0, 2, sizeof(ticks), ticks, sizeof(ticks[0]),
                                VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WAIT_BIT));
    uint64_t mask = UINT64_MAX >> (64 - g->timestamp_bits);
    return (double)((ticks[1] - ticks[0]) & mask) * g->props.limits.timestampPeriod;
}

int main(int argc, char **argv)
{
    if (argc != 2 || !argv[1][0] || argv[1][0]=='0' || strlen(argv[1]) > 4 ||
        strspn(argv[1], "0123456789") != strlen(argv[1]) || atoi(argv[1]) > 1000) {
        fputs("Usage: color-vulkan FRAMES(1..1000)\n", stderr);
        return 2;
    }
    const unsigned frames = (unsigned)atoi(argv[1]);
    setvbuf(stdout, NULL, _IOLBF, 0);
    Gpu g = {0};
    init(&g);
    uint8_t *host = malloc(OUTPUT_BYTES), *expected = malloc(OUTPUT_BYTES);
    if (!host || !expected) fail("host buffers");
    enum { REF, UPLOAD, RUN, READBACK, TOTAL, METRICS };
    Time totals[METRICS] = {{0}};
    double gpu_ns = 0;
    const VkSubmitInfo submit = {.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO, .commandBufferCount=1, .pCommandBuffers=&g.cmd};
    int result = 0;
    for (unsigned i = 0; i < frames + 3; ++i) {
        fill_frame(host, i);
        Time a = stamp();
        kernel(host, expected, 0, GROUPS);
        Time b = stamp();
        memcpy(g.src.mapped, host, INPUT_BYTES);
        sync_cache(&g, &g.src, 1);
        Time c = stamp();
        VK_OK(vkResetFences(g.device, 1, &g.fence));
        VK_OK(vkQueueSubmit(g.queue, 1, &submit, g.fence));
        VK_OK(vkWaitForFences(g.device, 1, &g.fence, VK_TRUE, 10000000000ULL));
        Time d = stamp();
        sync_cache(&g, &g.dst, 0);
        memcpy(host, g.dst.mapped, OUTPUT_BYTES);
        Time e = stamp();
        if (i >= 3) {
            add(&totals[REF],a,b); add(&totals[UPLOAD],b,c); add(&totals[RUN],c,d);
            add(&totals[READBACK],d,e); add(&totals[TOTAL],b,e);
            if (g.queries) gpu_ns += gpu_time(&g);
        }
        if (memcmp(host, expected, OUTPUT_BYTES)) {
            size_t at = 0;
            while (host[at] == expected[at]) ++at;
            fprintf(stderr, "FAIL frame=%u x=%zu y=%zu channel=%zu expected=%u actual=%u\n",
                    i, at/4%W, at/(W*4), at%4, expected[at], host[at]);
            result = 1;
            break;
        }
    }
    if (!result) {
        const char *labels[] = {"neon_reference","cpu_upload_flush","submit_wait","invalidate_cpu_readback","end_to_end"};
        for (unsigned j=0; j<METRICS; ++j)
            printf("mode=%s frames=%u wall_ms/frame=%.4f cpu_ms/frame=%.4f\n", labels[j], frames,
                   totals[j].wall / (1e6 * frames), totals[j].cpu / (1e6 * frames));
        if (g.queries) printf("gpu_dispatch_ms/frame=%.4f\n", gpu_ns / (1e6 * frames));
        else puts("gpu_dispatch_ms/frame=unavailable");
        struct rusage usage;
        printf("PASS full_frames_checked=%u bytes_per_frame=%u peak_rss_kib=%ld\n", frames+3, OUTPUT_BYTES,
               getrusage(RUSAGE_SELF, &usage) ? -1L : (long)usage.ru_maxrss);
    }
    free(host);
    free(expected);
    cleanup(&g);
    return result;
}
