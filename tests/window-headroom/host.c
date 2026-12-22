#include <assert.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <vulkan/vulkan_core.h>

typedef uint64_t UINT64;
#include "vkd3d_atomic.h"
#include "window_headroom.h"

#define MIB (1ull << 20)

struct vkd3d_vk_device_procs
{
    PFN_vkGetPhysicalDeviceMemoryProperties2 vkGetPhysicalDeviceMemoryProperties2;
};

struct d3d12_device
{
    struct vkd3d_vk_device_procs vk_procs;
    struct { bool EXT_memory_budget; } vk_info;
    VkPhysicalDeviceMemoryProperties memory_properties;
    VkPhysicalDevice vk_physical_device;
};

static unsigned int queries, lines, driver_heaps;
static uint64_t heap_size, reported_budget, reported_usage;
static char log_line[512];

static VKAPI_ATTR void VKAPI_CALL query_budget(VkPhysicalDevice physical_device, VkPhysicalDeviceMemoryProperties2 *props)
{
    VkPhysicalDeviceMemoryBudgetPropertiesEXT *budget = props->pNext;

    assert(physical_device == NULL);
    assert(props->sType == VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_PROPERTIES_2);
    assert(budget->sType == VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_BUDGET_PROPERTIES_EXT && !budget->pNext);
    assert(!budget->heapBudget[0] && !budget->heapUsage[0]);
    props->memoryProperties.memoryHeapCount = driver_heaps;
    props->memoryProperties.memoryHeaps[0].size = heap_size;
    budget->heapBudget[0] = reported_budget;
    budget->heapUsage[0] = reported_usage;
    ++queries;
}

static void log_info(const char *format, ...)
{
    va_list args;

    va_start(args, format);
    assert(vsnprintf(log_line, sizeof(log_line), format, args) < (int)sizeof(log_line));
    va_end(args);
    ++lines;
}

#define INFO log_info
#define VK_CALL(name) (vk_procs->name)
#include "observer.inc"

static void test_tracking(void)
{
    struct window_headroom state = {0};
    struct window_headroom_sample sample;

    assert(!window_headroom_track(&state, 1520 * MIB).index);
    assert(!window_headroom_track(&state, 16 * MIB).index);
    assert(!window_headroom_track(&state, 16 * MIB - 1).index);
    sample = window_headroom_track(&state, 16 * MIB);
    assert(sample.index == 1 && sample.before_bytes == 1552 * MIB - 1);
    sample = window_headroom_track(&state, UINT64_MAX);
    assert(sample.index == 2 && state.bytes == WINDOW_HEADROOM_END);
    assert(!window_headroom_track(&state, UINT64_MAX).index && state.bytes == WINDOW_HEADROOM_END);

    state = (struct window_headroom){.bytes = WINDOW_HEADROOM_BEGIN - 1};
    assert(window_headroom_track(&state, 16 * MIB).index == 1);
    state = (struct window_headroom){.bytes = WINDOW_HEADROOM_END - 1};
    assert(window_headroom_track(&state, 16 * MIB).index == 1);
    assert(!window_headroom_track(&state, 16 * MIB).index);
}

static void expect_report(struct d3d12_device *device, unsigned int query_count, const char *expected)
{
    const unsigned int old_queries = queries, old_lines = lines;
    struct window_headroom_sample sample = {.before_bytes = WINDOW_HEADROOM_BEGIN, .index = 2};

    vkd3d_window_headroom_report(device, sample, 16 * MIB);
    assert(queries == old_queries + query_count && lines == old_lines + 1);
    assert(strstr(log_line, "sample=2 before_bytes=1610612736 size_bytes=16777216"));
    assert(strstr(log_line, expected));
    assert(strchr(log_line, '\n') == log_line + strlen(log_line) - 1);
}

static void test_reporting(void)
{
    const char *unknown = "budget_known=0 headroom_bytes=0 would_wait=0 would_request_ms=0 wait_ms=0.";
    struct d3d12_device device = {0};
    device.vk_procs.vkGetPhysicalDeviceMemoryProperties2 = query_budget;
    device.memory_properties.memoryHeapCount = 1;
    expect_report(&device, 0, unknown);
    device.vk_info.EXT_memory_budget = true;
    device.vk_procs.vkGetPhysicalDeviceMemoryProperties2 = NULL;
    expect_report(&device, 0, unknown);
    device.vk_procs.vkGetPhysicalDeviceMemoryProperties2 = query_budget;
    device.memory_properties.memoryHeapCount = 2;
    expect_report(&device, 0, unknown);
    device.memory_properties.memoryHeapCount = 1;
    driver_heaps = 2;
    expect_report(&device, 1, unknown);
    driver_heaps = 1;
    heap_size = 3000 * MIB;
    expect_report(&device, 1, unknown);
    reported_budget = heap_size + 1;
    expect_report(&device, 1, unknown);

    reported_budget = 1000 * MIB;
    reported_usage = 728 * MIB;
    expect_report(&device, 1, "budget_known=1 headroom_bytes=285212672 would_wait=0 would_request_ms=0 wait_ms=0.");
    reported_usage += 1;
    expect_report(&device, 1, "budget_known=1 headroom_bytes=285212671 would_wait=1 would_request_ms=100 wait_ms=0.");
    reported_usage = reported_budget + MIB;
    expect_report(&device, 1, "budget_known=1 headroom_bytes=0 would_wait=1 would_request_ms=100 wait_ms=0.");
    assert(window_headroom_would_wait(UINT64_MAX, UINT64_MAX));
    assert(window_headroom_shadow_spent_ms == 200);
}

static void *reserve_shadow(void *argument)
{
    unsigned int i, total = 0;
    uint32_t *result = argument;

    for (i = 0; i < 30; ++i)
        total += vkd3d_window_headroom_shadow_reserve();
    *result = total;
    return NULL;
}

int main(void)
{
    pthread_t workers[8];
    uint32_t results[8], total = 0;
    unsigned int i;

    test_tracking();
    test_reporting();
    for (i = 0; i < 8; ++i)
        assert(!pthread_create(&workers[i], NULL, reserve_shadow, &results[i]));
    for (i = 0; i < 8; ++i)
    {
        assert(!pthread_join(workers[i], NULL));
        total += results[i];
    }
    assert(total == 2800 && window_headroom_shadow_spent_ms == 3000);
    assert(!vkd3d_window_headroom_shadow_reserve());
    puts("Checked request boundaries, fail-open budget reads, single-line log and concurrent shadow cap.");
    return 0;
}
