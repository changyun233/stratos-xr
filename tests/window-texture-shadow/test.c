#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "window_texture_shadow.h"

#define _WIN32 1
#define VK_IMAGE_ASPECT_COLOR_BIT 1u
#define VK_IMAGE_ASPECT_DEPTH_BIT 2u
#define VK_IMAGE_ASPECT_STENCIL_BIT 4u
#define VK_IMAGE_ASPECT_PLANE_0_BIT 16u
#define VK_IMAGE_ASPECT_PLANE_1_BIT 32u
#define VK_IMAGE_ASPECT_PLANE_2_BIT 64u
#define VK_REMAINING_ARRAY_LAYERS UINT32_MAX
#define VK_STRUCTURE_TYPE_MEMORY_BARRIER_2 1u
#define VK_STRUCTURE_TYPE_DEPENDENCY_INFO 2u
#define VK_STRUCTURE_TYPE_BUFFER_IMAGE_COPY_2 3u
#define VK_STRUCTURE_TYPE_COPY_IMAGE_TO_BUFFER_INFO_2 4u
#define VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT 1u
#define VK_ACCESS_2_MEMORY_WRITE_BIT 2u
#define VK_PIPELINE_STAGE_2_COPY_BIT 4u
#define VK_ACCESS_2_TRANSFER_WRITE_BIT 8u
#define VK_ACCESS_2_TRANSFER_READ_BIT 16u
#define VK_IMAGE_LAYOUT_GENERAL 1u
#define VK_CALL(name) (vk_procs->name)

typedef uint32_t VkImageAspectFlags;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { uint32_t aspectMask, mipLevel, baseArrayLayer, layerCount; } VkImageSubresourceLayers;
typedef struct
{
    uint32_t sType;
    uint64_t bufferOffset;
    VkImageSubresourceLayers imageSubresource;
    VkExtent3D imageExtent;
} VkBufferImageCopy2;
typedef struct
{
    uint32_t sType, srcImage, srcImageLayout, dstBuffer, regionCount;
    const VkBufferImageCopy2 *pRegions;
} VkCopyImageToBufferInfo2;
typedef struct { uint32_t sType, srcStageMask, srcAccessMask, dstStageMask, dstAccessMask; } VkMemoryBarrier2;
typedef struct
{
    uint32_t sType, memoryBarrierCount;
    const VkMemoryBarrier2 *pMemoryBarriers;
} VkDependencyInfo;

struct vkd3d_format_footprint { unsigned int block_width, block_height, block_byte_count; };
struct vkd3d_format
{
    uint32_t vk_aspect_mask, plane_count;
    const struct vkd3d_format_footprint *plane_footprints;
    struct vkd3d_format_footprint single_footprint;
};
struct d3d12_desc { struct { unsigned int Count; } SampleDesc; VkExtent3D extents[2]; };
struct d3d12_resource
{
    struct d3d12_desc desc;
    const struct vkd3d_format *format;
    bool window_texture_shadow_tracked;
    struct { uint32_t vk_image; } res;
    struct { uint64_t offset; struct { uint32_t vk_buffer; } resource; } mem;
};
struct vkd3d_subresource_tracking { struct d3d12_resource *resource; VkImageSubresourceLayers subresource; };
struct vkd3d_vk_device_procs
{
    void (*vkCmdPipelineBarrier2)(unsigned int command_buffer, const VkDependencyInfo *info);
    void (*vkCmdCopyImageToBuffer2)(unsigned int command_buffer, const VkCopyImageToBufferInfo2 *info);
};
struct d3d12_device { struct vkd3d_vk_device_procs vk_procs; };
struct d3d12_command_list
{
    struct d3d12_device *device;
    struct { unsigned int vk_command_buffer; } cmd;
    struct vkd3d_subresource_tracking *subresource_tracking;
    size_t subresource_tracking_count;
};

static struct window_texture_copy_counters measured;
static unsigned int commands, barriers, flushes, stats_updates;
static struct d3d12_device device;

static unsigned int d3d12_plane_index_from_vk_aspect(VkImageAspectFlags aspect)
{
    if (aspect == VK_IMAGE_ASPECT_PLANE_2_BIT)
        return 2;
    return aspect == VK_IMAGE_ASPECT_PLANE_1_BIT || aspect == VK_IMAGE_ASPECT_STENCIL_BIT;
}

static struct vkd3d_format_footprint vkd3d_format_footprint_for_plane(const struct vkd3d_format *format, unsigned int plane)
{
    return format->plane_footprints ? format->plane_footprints[plane] : format->single_footprint;
}

static VkExtent3D d3d12_resource_desc_get_vk_subresource_extent(const struct d3d12_desc *desc,
        const struct vkd3d_format *format, const VkImageSubresourceLayers *subresource)
{
    (void)format;
    if (subresource->aspectMask == VK_IMAGE_ASPECT_PLANE_1_BIT)
        return desc->extents[1];
    return desc->extents[0];
}

static void d3d12_command_list_check_end_of_command_list_cleanup(struct d3d12_command_list *list)
{
    assert(list->subresource_tracking_count);
    ++flushes;
}

static void mock_barrier(unsigned int command_buffer, const VkDependencyInfo *info)
{
    assert(command_buffer == 5 && info->memoryBarrierCount == 1);
    assert(info->pMemoryBarriers->srcStageMask == VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT);
    assert(info->pMemoryBarriers->dstAccessMask == (VK_ACCESS_2_TRANSFER_WRITE_BIT | VK_ACCESS_2_TRANSFER_READ_BIT));
    assert(flushes == barriers + 1);
    ++barriers;
}

static void mock_copy(unsigned int command_buffer, const VkCopyImageToBufferInfo2 *info)
{
    assert(command_buffer == 5 && info->regionCount == 1 && info->srcImageLayout == VK_IMAGE_LAYOUT_GENERAL);
    assert(info->srcImage == 9 && info->dstBuffer == 13 && info->pRegions->bufferOffset == 160);
    assert(flushes == barriers);
    ++commands;
}

static void vkd3d_window_texture_copied(struct d3d12_device *d, const struct window_texture_copy_counters *copy)
{
    assert(d == &device);
    window_texture_copy_merge(&measured, copy);
    ++stats_updates;
}

#include "record.inc"

static void test_recorded_copies(void)
{
    const struct vkd3d_format_footprint planar[] = {{1, 1, 1}, {1, 1, 2}};
    const struct vkd3d_format rgba = {VK_IMAGE_ASPECT_COLOR_BIT, 1, NULL, {1, 1, 4}};
    const struct vkd3d_format bc7 = {VK_IMAGE_ASPECT_COLOR_BIT, 1, NULL, {4, 4, 16}};
    const struct vkd3d_format nv12 = {VK_IMAGE_ASPECT_PLANE_0_BIT | VK_IMAGE_ASPECT_PLANE_1_BIT, 2, planar, {0}};
    struct d3d12_resource resources[] =
    {
        {{{1}, {{11, 5, 1}}}, &rgba, true, {9}, {160, {13}}},
        {{{1}, {{9, 5, 3}}}, &bc7, true, {9}, {160, {13}}},
        {{{1}, {{16, 8, 1}, {8, 4, 1}}}, &nv12, true, {9}, {160, {13}}},
        {{{4}, {{17, 9, 1}}}, &rgba, true, {9}, {160, {13}}},
        {{{1}, {{11, 5, 1}}}, &rgba, false, {9}, {160, {13}}},
    };
    struct vkd3d_subresource_tracking tracking[] =
    {
        {&resources[0], {VK_IMAGE_ASPECT_COLOR_BIT, 0, 7, 3}},
        {&resources[1], {VK_IMAGE_ASPECT_COLOR_BIT, 1, 0, 1}},
        {&resources[2], {VK_IMAGE_ASPECT_PLANE_1_BIT, 0, 0, 1}},
        {&resources[3], {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}},
        {&resources[4], {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}},
        {&resources[0], {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, VK_REMAINING_ARRAY_LAYERS}},
    };
    struct d3d12_command_list list = {&device, {5}, tracking, sizeof(tracking) / sizeof(tracking[0])};

    device.vk_procs.vkCmdPipelineBarrier2 = mock_barrier;
    device.vk_procs.vkCmdCopyImageToBuffer2 = mock_copy;
    d3d12_command_list_flush_subresource_updates(&list);
    assert(commands == 6 && barriers == 1 && list.subresource_tracking_count == 0 && stats_updates == 1);
    assert(measured.recorded_regions == 5 && measured.unknown_regions == 2);
    assert(measured.known_bytes == 11 * 5 * 3 * 4 + 3 * 2 * 3 * 16 + 8 * 4 * 2);
    d3d12_command_list_flush_subresource_updates(&list);
    assert(commands == 6 && barriers == 1 && stats_updates == 1);
    list.subresource_tracking = &tracking[4];
    list.subresource_tracking_count = 1;
    d3d12_command_list_flush_subresource_updates(&list);
    assert(commands == 7 && barriers == 2 && stats_updates == 1);
}

static void test_footprint_and_lifetime(void)
{
    struct window_texture_shadow_counters stats = {0};
    struct window_texture_copy_counters huge = {.recorded_regions = 1, .known_bytes = UINT64_MAX};
    uint64_t bytes;
    char row[512];
    const char *expected = "13,5,1,0,1,2,2,0,0,0,0,200,160,300,256,6,18446744073709551615,2,1\n";

    assert(window_texture_copy_payload(1, 1, 1, 1, 4, 4, 8, &bytes) && bytes == 8);
    assert(!window_texture_copy_payload(1, 1, 1, 0, 4, 4, 8, &bytes));
    assert(!window_texture_copy_payload(UINT32_MAX, UINT32_MAX, 4, 1, 1, 1, 4, &bytes));

    window_texture_shadow_add(&stats, 200, 100, 256);
    window_texture_shadow_remove(&stats, 200, 100, 256);
    window_texture_shadow_add(&stats, 60, 160, 0);
    window_texture_shadow_remove(&stats, 60, 160, 0);
    assert(!stats.live && !stats.both_bytes && stats.peak_both_bytes == 300);
    assert(stats.peak_image_bytes == 200 && stats.peak_shadow_bytes == 160);

    window_texture_copy_merge(&stats.copy, &measured);
    window_texture_copy_merge(&stats.copy, &huge);
    assert(window_texture_shadow_row(row, sizeof(row), &stats, 13, 5, true) == strlen(expected));
    assert(strcmp(row, expected) == 0);
    volatile size_t small_capacity = 5;
    assert(!window_texture_shadow_row(row, small_capacity, &stats, 13, 5, true));
}

int main(void)
{
    test_recorded_copies();
    test_footprint_and_lifetime();
    printf("recorded_regions=%"PRIu64" known_B=%"PRIu64" unknown_regions=%"PRIu64"\n",
            measured.recorded_regions, measured.known_bytes, measured.unknown_regions);
    return 0;
}
