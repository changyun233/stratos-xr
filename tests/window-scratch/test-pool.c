// Exercise the actual get/return paths with a simulated Vulkan allocation result and original lock scopes.
#include <assert.h>
#include <stddef.h>
#include <pthread.h>
#include "window_scratch_stats.h"
typedef int HRESULT;
typedef uint64_t VkDeviceSize;
#define S_OK 0
#define WARN(...) ((void)0)
#define FIXME(...) ((void)0)
enum vkd3d_scratch_pool_kind
{
    storage,
    indirect,
    uniform
};
struct vkd3d_scratch_buffer
{
    struct
    {
        struct
        {
            uint64_t size;
        } resource;
        struct
        {
            uint64_t size;
            unsigned vk_memory_type;
        } device_allocation;
    } allocation;
    uint64_t offset;
};
struct d3d12_device_scratch_pool
{
    struct vkd3d_scratch_buffer scratch_buffers[4];
    size_t scratch_buffer_count, scratch_buffer_size, high_water_mark;
    uint64_t block_size;
};
struct window_alloc_trace
{
    struct window_scratch_sample sample[3];
};
struct d3d12_device
{
    struct d3d12_device_scratch_pool scratch_pools[3];
    pthread_mutex_t mutex;
    struct window_alloc_trace *window_alloc_trace;
};
static void vkd3d_window_scratch_take(struct window_alloc_trace *t, unsigned k, uint64_t b)
{
    window_scratch_take(&t->sample[k].idle, b);
}
static void vkd3d_window_scratch_put(struct window_alloc_trace *t, unsigned k, uint64_t b)
{
    window_scratch_put(&t->sample[k].idle, b);
}
static unsigned n_destroy;
static HRESULT d3d12_device_create_scratch_buffer(struct d3d12_device *d, unsigned k, uint64_t size,
                                                  uint32_t mask, struct vkd3d_scratch_buffer *s)
{
    if (!mask)
        return -1;
    s->allocation.device_allocation.vk_memory_type = __builtin_ctz(mask);
    s->allocation.resource.size = size;
    s->offset = 0;
    s->allocation.device_allocation.size = size + (s->allocation.device_allocation.vk_memory_type + 1) * 4096;
    if (d->window_alloc_trace)
        ++d->window_alloc_trace->sample[k].created;
    return S_OK;
}
static void d3d12_device_destroy_scratch_buffer(struct d3d12_device *d, const struct vkd3d_scratch_buffer *s)
{
    assert(s->allocation.device_allocation.size);
    (void)d;
    ++n_destroy;
}
#define _WIN32
#include "pool.inc"
int main(void)
{
    struct window_alloc_trace t = {0};
    struct d3d12_device d = {.mutex = PTHREAD_MUTEX_INITIALIZER, .window_alloc_trace = &t};
    const uint64_t size = 1024 * 1024;
    for (unsigned i = 0; i < 3; ++i)
    {
        struct vkd3d_scratch_buffer a, b, got, huge, other;
        struct d3d12_device_scratch_pool *p = &d.scratch_pools[i];
        p->block_size = size;
        p->scratch_buffer_size = 2;
        assert(!d3d12_device_get_scratch_buffer(&d, i, 1, 1, &a));
        assert(!d3d12_device_get_scratch_buffer(&d, i, 1, 2, &b));
        assert(!d3d12_device_get_scratch_buffer(&d, i, 1, 4, &other));
        d3d12_device_return_scratch_buffer(&d, i, &a);
        d3d12_device_return_scratch_buffer(&d, i, &b);
        d3d12_device_return_scratch_buffer(&d, i, &other); // full
        assert(!d3d12_device_get_scratch_buffer(&d, i, size + 1, 1, &huge));
        d3d12_device_return_scratch_buffer(&d, i, &huge); // wrong size
        assert(d3d12_device_get_scratch_buffer(&d, i, 1, 0, &got) < 0);
        assert(!d3d12_device_get_scratch_buffer(&d, i, 1, 1, &got)); // select non-last by memory type
        assert(got.allocation.device_allocation.size == size + 4096 && p->scratch_buffer_count == 1);
        assert(t.sample[i].idle.count == 1 && t.sample[i].idle.bytes == size + 8192 &&
               t.sample[i].idle.reused == 1);
        assert(t.sample[i].idle.peak_count == 2 && t.sample[i].idle.peak_bytes == 2 * size + 12288 &&
               t.sample[i].created == 4);
    }
    assert(n_destroy == 6);
    puts("scratch pool: matched type, non-last removal, oversized, rejected and excess returns passed");
}
