/* Compile the exact candidate Reset and completion functions with mock Vulkan. */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "window_cmdpool.h"

#define _WIN32 1
#define VK_NULL_HANDLE 0
#define VK_SUCCESS 0
#define VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO 40
#define VK_COMMAND_BUFFER_LEVEL_PRIMARY 0
#define VKD3D_SCRATCH_POOL_KIND_COUNT 3
#define VKD3D_QUEUE_TIMELINE_TRACE_STATE_TYPE_COMMAND_ALLOCATOR_RESET 1
#define VK_CALL(name) (vk_procs->name)
#define vkd3d_atomic_uint32_load_explicit(pointer, order) (*(pointer))
#define vkd3d_atomic_uint32_store_explicit(pointer, value, order) (*(pointer) = (value))
#define STDMETHODCALLTYPE
#define S_OK 0
#define E_FAIL (-1)
#define FAILED(value) ((value) < 0)
#define TRACE(...) ((void)0)
#define INFO(...) ((void)0)
#define WARN(...) ((void)0)
#define ERR(...) ((void)0)
#define vkd3d_free free

typedef int VkResult;
typedef int HRESULT;
typedef unsigned LONG;
typedef uint32_t VkCommandBuffer;
typedef uint32_t VkCommandPool;
typedef struct d3d12_command_allocator ID3D12CommandAllocator;

typedef struct
{
    int sType, level;
    void *pNext;
    VkCommandPool commandPool;
    uint32_t commandBufferCount;
} VkCommandBufferAllocateInfo;

enum handle_state { never, allocated, in_flight, free_list, destroyed };

struct mock_vk
{
    struct
    {
        VkCommandPool pool;
        enum handle_state state;
    } buffers[1024];
    unsigned int next_handle, reset_calls, free_calls, trim_calls, returned, destroyed_count;
    VkCommandPool last_reset_success_pool;
    unsigned int resources_freed, timeline_markers;
    unsigned int expected_reset_before_free;
    bool fail_reset, emulate_noop_trim;
};

struct vkd3d_vk_device_procs
{
    VkResult (*vkAllocateCommandBuffers)(struct mock_vk *, const VkCommandBufferAllocateInfo *, VkCommandBuffer *);
    VkResult (*vkResetCommandPool)(struct mock_vk *, VkCommandPool, unsigned int);
    void (*vkFreeCommandBuffers)(struct mock_vk *, VkCommandPool, uint32_t, const VkCommandBuffer *);
    void (*vkTrimCommandPool)(struct mock_vk *, VkCommandPool, unsigned int);
};

struct d3d12_device
{
    struct vkd3d_vk_device_procs vk_procs;
    struct mock_vk *vk_device;
    int queue_timeline_trace;
    bool window_cmdpool_trim_enabled;
    bool removed;
};

struct d3d12_command_allocator_command_pool
{
    struct {
        VkCommandBuffer *command_buffers;
        size_t command_buffers_size, command_buffer_count;
    } recycled, pending;
    VkCommandPool vk_command_pool;
    struct window_cmdpool_history window_cmdpool_history;
};

struct d3d12_command_list { bool is_recording; };
struct d3d12_resource { int unused; };
struct vkd3d_fence_worker { int unused; };
struct vkd3d_waiting_fence_submission_info
{
    struct d3d12_command_allocator **command_allocators;
    size_t num_command_allocators;
    struct d3d12_resource **retained_resources;
    size_t num_retained_resources;
};

struct d3d12_command_allocator
{
    struct d3d12_device *device;
    uint32_t internal_refcount, window_cmdpool_trim_unsafe;
    struct d3d12_command_list *current_command_list;
    struct d3d12_command_allocator_command_pool primary_pool, fallback_pool;
    struct { size_t scratch_buffer_count; int scratch_buffers[1]; } scratch_pools[3];
    size_t query_pool_count;
    int query_pools[1], active_query_pools[1];
};

static int hresult_from_vk_result(VkResult result) { return result; }
static int d3d12_device_removed_reason(struct d3d12_device *device) { return device->removed ? E_FAIL : S_OK; }
static ID3D12CommandAllocator *impl_from_ID3D12CommandAllocator(ID3D12CommandAllocator *allocator) { return allocator; }
static void d3d12_resource_decref_retained(struct d3d12_resource *resource) {}
static void d3d12_command_allocator_dec_ref(struct d3d12_command_allocator *allocator)
{
    assert(allocator->internal_refcount > 1);
    allocator->internal_refcount--;
}
static void d3d12_command_allocator_free_resources(struct d3d12_command_allocator *allocator)
{
    allocator->device->vk_device->resources_freed++;
}
static void vkd3d_queue_timeline_trace_register_instantaneous(int *counter, int event, size_t pending) { ++*counter; }
static void d3d12_device_return_scratch_buffer(struct d3d12_device *device, size_t pool, int *scratch) {}
static void d3d12_device_return_query_pool(struct d3d12_device *device, int *pool) {}

static bool vkd3d_array_reserve(void **ptr, size_t *capacity, size_t count, size_t size)
{
    if (count > *capacity)
    {
        *ptr = realloc(*ptr, count * size);
        assert(*ptr);
        *capacity = count;
    }
    return true;
}

static VkResult mock_allocate(struct mock_vk *vk, const VkCommandBufferAllocateInfo *info, VkCommandBuffer *out)
{
    assert(info->commandPool && info->commandBufferCount == 1 && info->sType == 40 && info->level == 0);
    for (VkCommandBuffer i = 1; i <= vk->next_handle; i++)
    {
        if (vk->buffers[i].pool == info->commandPool && vk->buffers[i].state == free_list)
        {
            vk->buffers[i].state = allocated;
            *out = i;
            return VK_SUCCESS;
        }
    }

    *out = ++vk->next_handle;
    assert(*out < sizeof(vk->buffers) / sizeof(vk->buffers[0]));
    vk->buffers[*out].pool = info->commandPool;
    vk->buffers[*out].state = allocated;
    return VK_SUCCESS;
}

static VkResult mock_reset(struct mock_vk *vk, VkCommandPool pool, unsigned int flags)
{
    assert(pool && !flags);
    for (VkCommandBuffer i = 1; i <= vk->next_handle; i++)
        assert(vk->buffers[i].pool != pool || vk->buffers[i].state != in_flight);
    vk->reset_calls++;
    vk->last_reset_success_pool = vk->fail_reset ? 0 : pool;
    return vk->fail_reset ? -7 : VK_SUCCESS;
}

static void mock_free(struct mock_vk *vk, VkCommandPool pool, uint32_t count, const VkCommandBuffer *buffers)
{
    assert(pool && count);
    if (vk->expected_reset_before_free)
        assert(vk->reset_calls == vk->expected_reset_before_free && vk->last_reset_success_pool == pool);
    vk->free_calls++;
    for (uint32_t i = 0; i < count; i++)
    {
        VkCommandBuffer buffer = buffers[i];
        assert(vk->buffers[buffer].state == allocated && vk->buffers[buffer].pool == pool);
        vk->buffers[buffer].state = free_list;
        vk->returned++;
    }
}

static void mock_trim(struct mock_vk *vk, VkCommandPool pool, unsigned int flags)
{
    assert(pool && !flags && vk->last_reset_success_pool == pool);
    vk->trim_calls++;
    if (!vk->emulate_noop_trim)
    {
        for (VkCommandBuffer i = 1; i <= vk->next_handle; i++)
            if (vk->buffers[i].pool == pool && vk->buffers[i].state == free_list)
            {
                vk->buffers[i].state = destroyed;
                vk->destroyed_count++;
            }
    }
}

#include "implementation.inc"

struct fixture
{
    struct mock_vk vk;
    struct d3d12_device device;
    struct d3d12_command_allocator allocator;
};

static void init(struct fixture *f, bool enabled)
{
    struct d3d12_command_allocator *a = &f->allocator;
    memset(f, 0, sizeof(*f));
    f->device.vk_device = &f->vk;
    f->device.vk_procs = (struct vkd3d_vk_device_procs){mock_allocate, mock_reset, mock_free, mock_trim};
    f->device.window_cmdpool_trim_enabled = enabled;
    a->device = &f->device;
    a->internal_refcount = 1;
    a->primary_pool.vk_command_pool = 1;
    a->primary_pool.pending.command_buffers = malloc(sizeof(VkCommandBuffer));
    a->primary_pool.pending.command_buffers_size = 1;
    a->primary_pool.recycled.command_buffers = malloc(sizeof(VkCommandBuffer));
    a->primary_pool.recycled.command_buffers_size = 1;
    assert(a->primary_pool.pending.command_buffers && a->primary_pool.recycled.command_buffers);
}

static void cleanup(struct fixture *f)
{
    free(f->allocator.primary_pool.pending.command_buffers);
    free(f->allocator.primary_pool.recycled.command_buffers);
    free(f->allocator.fallback_pool.pending.command_buffers);
    free(f->allocator.fallback_pool.recycled.command_buffers);
}

/* Record N simulated lists before handing any back. An actual successful
 * timeline completion would make the allocated handles safe to reset. */
static void use(struct fixture *f, struct d3d12_command_allocator_command_pool *pool, size_t n, bool complete)
{
    assert(!pool->pending.command_buffer_count);
    assert(vkd3d_array_reserve((void **)&pool->pending.command_buffers, &pool->pending.command_buffers_size,
            n, sizeof(VkCommandBuffer)));
    for (size_t i = 0; i < n; i++)
    {
        VkCommandBuffer buffer = d3d12_command_allocator_allocate_vk_command_buffer(pool, &f->device);
        assert(buffer && f->vk.buffers[buffer].state == allocated);
        pool->pending.command_buffers[pool->pending.command_buffer_count++] = buffer;
        if (!complete)
            f->vk.buffers[buffer].state = in_flight;
    }
    if (!complete)
        f->allocator.internal_refcount++;
}

static void low_reset(struct fixture *f, unsigned count)
{
    use(f, &f->allocator.primary_pool, count, true);
    assert(d3d12_command_allocator_Reset(&f->allocator) == S_OK);
}

static void verify_counts(bool enabled, bool noop)
{
    struct fixture f;
    struct d3d12_command_allocator_command_pool *p = &f.allocator.primary_pool;
    unsigned retained, new_handles, before_reburst;
    unsigned int expected = enabled ? 16 : 96;
    init(&f, enabled);
    f.vk.emulate_noop_trim = noop;
    low_reset(&f, 96);
    low_reset(&f, 4);
    low_reset(&f, 4);
    assert(f.vk.trim_calls == 0);
    f.vk.expected_reset_before_free = f.vk.reset_calls + 1;
    low_reset(&f, 4);
    f.vk.expected_reset_before_free = 0;
    assert(p->recycled.command_buffer_count == expected);
    assert(f.vk.trim_calls == (enabled ? 1u : 0u));
    /* Three LIFO pop/append cycles reverse just the four latest handles. */
    for (unsigned i = 0; i < expected - 4; i++)
        assert(p->recycled.command_buffers[i] == 97 - expected + i);
    for (unsigned i = 0; i < 4; i++)
        assert(p->recycled.command_buffers[expected - 4 + i] == 96 - i);

    retained = p->recycled.command_buffer_count;
    assert(f.vk.returned == 96 - expected);
    assert(f.vk.destroyed_count == (noop ? 0 : 96 - expected));
    for (unsigned i = 0; i < 10; i++)
        low_reset(&f, 4);
    assert(f.vk.trim_calls == (enabled ? 1u : 0u));

    before_reburst = f.vk.next_handle;
    low_reset(&f, 96);
    new_handles = f.vk.next_handle - before_reburst;
    assert(new_handles == (enabled && !noop ? 80u : 0u));
    printf("%s,%u,%u,%u,%u,%u\n", !enabled ? "baseline" : noop ? "free_without_effective_trim" : "free_and_trim",
            retained, f.vk.returned, f.vk.destroyed_count, f.vk.trim_calls, new_handles);
    cleanup(&f);
}

static void verify_live_handle_is_excluded(void)
{
    struct fixture f;
    struct d3d12_command_allocator_command_pool *p = &f.allocator.primary_pool;
    VkCommandBuffer still_owned;

    init(&f, true);
    low_reset(&f, 96);
    /* A closed list can still own its assigned handle at Reset. That handle
     * is absent from both recycled and pending and is not a trim candidate. */
    still_owned = d3d12_command_allocator_allocate_vk_command_buffer(p, &f.device);
    low_reset(&f, 4);
    low_reset(&f, 4);
    low_reset(&f, 4);
    assert(f.vk.trim_calls == 1 && f.vk.destroyed_count == 79);
    assert(f.vk.buffers[still_owned].state == allocated);
    assert(p->recycled.command_buffer_count == 16);
    for (unsigned i = 0; i < 16; i++)
        assert(p->recycled.command_buffers[i] != still_owned);
    cleanup(&f);
}

static void verify_burst_cap_and_busy_streak(void)
{
    struct fixture f;
    struct d3d12_command_allocator_command_pool *p = &f.allocator.primary_pool;
    init(&f, true);
    low_reset(&f, 300);
    assert(p->recycled.command_buffer_count == 256 && f.vk.returned == 44);
    assert(!f.vk.trim_calls && !f.vk.destroyed_count);
    low_reset(&f, 4);
    low_reset(&f, 4);
    low_reset(&f, 9);
    assert(p->window_cmdpool_history.quiet_resets == 0 && !f.vk.trim_calls);
    low_reset(&f, 4);
    low_reset(&f, 4);
    assert(!f.vk.trim_calls);
    low_reset(&f, 4);
    assert(f.vk.trim_calls == 1 && f.vk.returned == 284 && f.vk.destroyed_count == 284);
    assert(p->recycled.command_buffer_count == 16);
    printf("stock_overflow_then_trim,16,284,284,1,\n");
    cleanup(&f);
}

static void verify_protections(void)
{
    struct fixture f;
    struct d3d12_command_list list = {true};
    struct d3d12_command_allocator_command_pool *p = &f.allocator.primary_pool;
    struct vkd3d_waiting_fence_submission_info info = {0};
    unsigned resets;
    init(&f, true);
    low_reset(&f, 96);
    low_reset(&f, 4);
    low_reset(&f, 4);

    resets = f.vk.reset_calls;
    f.allocator.current_command_list = &list;
    assert(d3d12_command_allocator_Reset(&f.allocator) == E_FAIL);
    assert(f.vk.reset_calls == resets);
    f.allocator.current_command_list = NULL;
    use(&f, p, 4, false);
    assert(d3d12_command_allocator_Reset(&f.allocator) == S_OK);
    assert(f.vk.reset_calls == resets && !f.vk.trim_calls && p->pending.command_buffer_count == 4);

    for (unsigned complete = 0; complete < 2; complete++)
    {
        if (complete)
        {
            init(&f, true);
            low_reset(&f, 96);
            low_reset(&f, 4);
            low_reset(&f, 4);
            use(&f, p, 4, false);
        }
        info.command_allocators = malloc(sizeof(*info.command_allocators));
        assert(info.command_allocators);
        info.command_allocators[0] = &f.allocator;
        info.num_command_allocators = 1;
        if (complete)
            for (size_t i = 0; i < p->pending.command_buffer_count; i++)
                f.vk.buffers[p->pending.command_buffers[i]].state = allocated;
        vkd3d_waiting_fence_release_submission(NULL, &info, complete);
        assert(f.allocator.internal_refcount == 1 && f.allocator.window_cmdpool_trim_unsafe == !complete);
        if (!complete)
        {
            /* A cancelled callback does not end the underlying mock work. */
            for (size_t i = 0; i < p->pending.command_buffer_count; i++)
                f.vk.buffers[p->pending.command_buffers[i]].state = allocated;
        }
        assert(d3d12_command_allocator_Reset(&f.allocator) == S_OK);
        assert(f.vk.trim_calls == complete && p->recycled.command_buffer_count == (complete ? 16u : 96u));
        cleanup(&f);
    }

    for (unsigned mode = 0; mode < 3; mode++)
    {
        init(&f, true);
        low_reset(&f, 96);
        low_reset(&f, 4);
        low_reset(&f, 4);
        f.device.removed = mode == 0;
        if (mode == 1)
            f.device.vk_procs.vkTrimCommandPool = NULL;
        f.vk.fail_reset = mode == 2;
        assert(d3d12_command_allocator_Reset(&f.allocator) == (mode == 2 ? -7 : S_OK));
        assert(f.vk.trim_calls == 0 && f.vk.returned == 0);
        if (mode == 2)
        {
            assert(f.allocator.window_cmdpool_trim_unsafe);
            f.vk.fail_reset = false;
            low_reset(&f, 4);
            assert(f.vk.trim_calls == 0);
        }
        cleanup(&f);
    }

    init(&f, true);
    f.allocator.fallback_pool.vk_command_pool = 2;
    f.allocator.fallback_pool.pending.command_buffers = malloc(sizeof(VkCommandBuffer));
    f.allocator.fallback_pool.pending.command_buffers_size = 1;
    f.allocator.fallback_pool.recycled.command_buffers = malloc(sizeof(VkCommandBuffer));
    f.allocator.fallback_pool.recycled.command_buffers_size = 1;
    use(&f, &f.allocator.fallback_pool, 96, true);
    low_reset(&f, 10);
    for (unsigned i = 0; i < 3; i++)
    {
        use(&f, &f.allocator.fallback_pool, 4, true);
        low_reset(&f, 10);
    }
    assert(f.vk.trim_calls == 1 && p->recycled.command_buffer_count == 10);
    assert(f.allocator.fallback_pool.recycled.command_buffer_count == 16);
    cleanup(&f);
}

int main(void)
{
    puts("variant,retained,returned,destroyed,trim_calls,new_on_reburst");
    verify_counts(false, false);
    verify_counts(true, true);
    verify_counts(true, false);
    verify_live_handle_is_excluded();
    verify_burst_cap_and_busy_streak();
    verify_protections();
    return 0;
}
