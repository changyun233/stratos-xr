/*
 * qcom_blockmatch_probe.c — Standalone headless Adreno 840 VK_QCOM_image_processing2
 * silicon compute verification probe.
 *
 * Strictly headless & read-only: opens /system/lib64/libvulkan.so, creates an offscreen
 * Vulkan compute pipeline using qcom_blockmatch_mv_spv.h, runs on two synthetic 256x256
 * R8_UNORM frames:
 *   - Left half  (x=32..112, y=64..192): smooth textured terrain patch translated (+4, +2) px
 *   - Right half (x=144..224, y=64..192): high-contrast cockpit PFD/ND digit grid (zero-MV guard)
 * Measures GPU timestamp microseconds, reports recovered MV + cockpit fallback rate,
 * destroys all resources, and exits 0.
 */
#include <dlfcn.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "qcom_blockmatch_mv_spv.h"

typedef uint32_t VkFlags;
typedef uint32_t VkBool32;
typedef int32_t  VkResult;
typedef int32_t  VkStructureType;
typedef uint64_t VkDeviceSize;
typedef uint64_t VkHandle;
typedef void*    VkInstance;
typedef void*    VkPhysicalDevice;
typedef void*    VkDevice;
typedef void*    VkQueue;
typedef void*    VkCommandBuffer;

#define VK_SUCCESS 0
#define VK_WHOLE_SIZE (~0ULL)
#define IMG_W 256u
#define IMG_H 256u
#define BLOCK_SZ 4u
#define SEARCH_RAD 8u
#define WIN_SZ (2u * SEARCH_RAD + 1u) /* 17x17 <= 32x32 */

#define VK_FMT_R8_UNORM 9
#define VK_FMT_R16G16_SFLOAT 83
#define VK_FMT_R32_SFLOAT 100
#define VK_IMG_TYPE_2D 1
#define VK_IMG_VIEW_2D 1
#define VK_IMG_USAGE_SAMPLED 0x04u
#define VK_IMG_USAGE_STORAGE 0x08u
#define VK_IMG_USAGE_TRANSFER_SRC 0x01u
#define VK_IMG_USAGE_TRANSFER_DST 0x02u
#define VK_IMG_USAGE_SAMPLE_BLOCK_MATCH_QCOM (1u << 21)
#define VK_BUF_USAGE_TRANSFER_SRC 0x01u
#define VK_BUF_USAGE_TRANSFER_DST 0x02u
#define VK_MEM_DEVICE_LOCAL 0x01u
#define VK_MEM_HOST_VISIBLE 0x02u
#define VK_MEM_HOST_COHERENT 0x04u
#define VK_LAYOUT_UNDEFINED 0
#define VK_LAYOUT_GENERAL 1
#define VK_LAYOUT_SHADER_RO 5
#define VK_LAYOUT_TRANSFER_SRC 6
#define VK_LAYOUT_TRANSFER_DST 7
#define VK_SAMPLER_CREATE_IMAGE_PROCESSING_BIT_QCOM (1u << 4)
#define VK_DESC_COMBINED_SAMPLER 1
#define VK_DESC_STORAGE_IMAGE 3
#define VK_DESC_BLOCK_MATCH_QCOM 1000440001
#define VK_STAGE_COMPUTE 0x20u
#define VK_PIPE_STAGE_TOP 0x1u
#define VK_PIPE_STAGE_COMPUTE 0x800u
#define VK_PIPE_STAGE_TRANSFER 0x1000u
#define VK_PIPE_STAGE_BOTTOM 0x2000u
#define VK_PIPE_STAGE_HOST 0x4000u
#define VK_ACCESS_TRANSFER_READ 0x800u
#define VK_ACCESS_TRANSFER_WRITE 0x1000u
#define VK_ACCESS_SHADER_READ 0x20u
#define VK_ACCESS_SHADER_WRITE 0x40u
#define VK_ACCESS_HOST_READ 0x2000u
#define VK_QUERY_TYPE_TIMESTAMP 2

typedef struct { uint32_t width, height; } VkExtent2D;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { int32_t x, y, z; } VkOffset3D;
typedef struct { char extensionName[256]; uint32_t specVersion; } VkExtensionProperties;
typedef struct { VkDeviceSize size, alignment; uint32_t memoryTypeBits; } VkMemoryRequirements;
typedef struct { VkFlags propertyFlags; uint32_t heapIndex; } VkMemoryType;
typedef struct { VkDeviceSize size; VkFlags flags; } VkMemoryHeap;
typedef struct { uint32_t memoryTypeCount; VkMemoryType memoryTypes[32]; uint32_t memoryHeapCount; VkMemoryHeap memoryHeaps[16]; } VkPhysicalDeviceMemoryProperties;
typedef struct { VkFlags queueFlags; uint32_t queueCount; uint32_t timestampValidBits; VkExtent3D minImageTransferGranularity; } VkQueueFamilyProperties;

typedef struct { VkStructureType sType; const void *pNext; const char *pApplicationName; uint32_t applicationVersion; const char *pEngineName; uint32_t engineVersion; uint32_t apiVersion; } VkApplicationInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; const VkApplicationInfo *pApplicationInfo; uint32_t enabledLayerCount; const char *const *ppEnabledLayerNames; uint32_t enabledExtensionCount; const char *const *ppEnabledExtensionNames; } VkInstanceCreateInfo;
typedef struct { VkStructureType sType; void *pNext; VkBool32 f[55]; } VkPhysicalDeviceFeatures2;
typedef struct { VkStructureType sType; void *pNext; VkBool32 textureSampleWeighted, textureBoxFilter, textureBlockMatch; } VkPhysicalDeviceImageProcessingFeaturesQCOM;
typedef struct { VkStructureType sType; void *pNext; VkBool32 textureBlockMatch2; } VkPhysicalDeviceImageProcessing2FeaturesQCOM;
typedef struct { VkStructureType sType; void *pNext; VkExtent2D maxBlockMatchWindow; } VkPhysicalDeviceImageProcessing2PropertiesQCOM;
typedef struct { VkStructureType sType; void *pNext; uint32_t apiVersion, driverVersion, vendorID, deviceID, deviceType; char deviceName[256]; uint8_t uuid[16]; uint32_t limits_pad[133]; } VkPhysicalDeviceProperties2;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t queueFamilyIndex, queueCount; const float *pQueuePriorities; } VkDeviceQueueCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t queueCreateInfoCount; const VkDeviceQueueCreateInfo *pQueueCreateInfos; uint32_t enabledLayerCount; const char *const *ppEnabledLayerNames; uint32_t enabledExtensionCount; const char *const *ppEnabledExtensionNames; const void *pEnabledFeatures; } VkDeviceCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; int32_t imageType, format; VkExtent3D extent; uint32_t mipLevels, arrayLayers, samples; int32_t tiling; VkFlags usage; int32_t sharingMode; uint32_t queueFamilyIndexCount; const uint32_t *pQueueFamilyIndices; int32_t initialLayout; } VkImageCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkDeviceSize allocationSize; uint32_t memoryTypeIndex; } VkMemoryAllocateInfo;
typedef struct { int32_t r, g, b, a; } VkComponentMapping;
typedef struct { VkFlags aspectMask; uint32_t baseMipLevel, levelCount, baseArrayLayer, layerCount; } VkImageSubresourceRange;
typedef struct { VkFlags aspectMask; uint32_t mipLevel, baseArrayLayer, layerCount; } VkImageSubresourceLayers;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; VkHandle image; int32_t viewType, format; VkComponentMapping components; VkImageSubresourceRange subresourceRange; } VkImageViewCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkExtent2D windowExtent; uint32_t windowCompareMode; } VkSamplerBlockMatchWindowCreateInfoQCOM;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; int32_t magFilter, minFilter, mipmapMode, addressModeU, addressModeV, addressModeW; float mipLodBias; VkBool32 anisotropyEnable; float maxAnisotropy; VkBool32 compareEnable; int32_t compareOp; float minLod, maxLod; int32_t borderColor; VkBool32 unnormalizedCoordinates; } VkSamplerCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; VkDeviceSize size; VkFlags usage; int32_t sharingMode; uint32_t queueFamilyIndexCount; const uint32_t *pQueueFamilyIndices; } VkBufferCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; size_t codeSize; const uint32_t *pCode; } VkShaderModuleCreateInfo;
typedef struct { uint32_t binding; int32_t descriptorType; uint32_t descriptorCount; VkFlags stageFlags; const void *pImmutableSamplers; } VkDescriptorSetLayoutBinding;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t bindingCount; const VkDescriptorSetLayoutBinding *pBindings; } VkDescriptorSetLayoutCreateInfo;
typedef struct { int32_t type; uint32_t descriptorCount; } VkDescriptorPoolSize;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t maxSets; uint32_t poolSizeCount; const VkDescriptorPoolSize *pPoolSizes; } VkDescriptorPoolCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkHandle descriptorPool; uint32_t descriptorSetCount; const VkHandle *pSetLayouts; } VkDescriptorSetAllocateInfo;
typedef struct { VkHandle sampler, imageView; int32_t imageLayout; } VkDescriptorImageInfo;
typedef struct { VkStructureType sType; const void *pNext; VkHandle dstSet; uint32_t dstBinding, dstArrayElement, descriptorCount; int32_t descriptorType; const VkDescriptorImageInfo *pImageInfo; const void *pBufferInfo; const void *pTexelBufferView; } VkWriteDescriptorSet;
typedef struct { VkFlags stageFlags; uint32_t offset, size; } VkPushConstantRange;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t setLayoutCount; const VkHandle *pSetLayouts; uint32_t pushConstantRangeCount; const VkPushConstantRange *pPushConstantRanges; } VkPipelineLayoutCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; VkFlags stage; VkHandle module; const char *pName; const void *pSpecializationInfo; } VkPipelineShaderStageCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; VkPipelineShaderStageCreateInfo stage; VkHandle layout; VkHandle basePipelineHandle; int32_t basePipelineIndex; } VkComputePipelineCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t queueFamilyIndex; } VkCommandPoolCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkHandle commandPool; int32_t level; uint32_t commandBufferCount; } VkCommandBufferAllocateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; const void *pInheritanceInfo; } VkCommandBufferBeginInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags srcAccessMask, dstAccessMask; int32_t oldLayout, newLayout; uint32_t srcQueueFamilyIndex, dstQueueFamilyIndex; VkHandle image; VkImageSubresourceRange subresourceRange; } VkImageMemoryBarrier;
typedef struct { VkDeviceSize bufferOffset; uint32_t bufferRowLength, bufferImageHeight; VkImageSubresourceLayers imageSubresource; VkOffset3D imageOffset; VkExtent3D imageExtent; } VkBufferImageCopy;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t queryType, queryCount; VkFlags pipelineStatistics; } VkQueryPoolCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; uint32_t waitSemaphoreCount; const VkHandle *pWaitSemaphores; const VkFlags *pWaitDstStageMask; uint32_t commandBufferCount; const VkCommandBuffer *pCommandBuffers; uint32_t signalSemaphoreCount; const VkHandle *pSignalSemaphores; } VkSubmitInfo;

typedef struct {
    uint32_t image_size[2];
    uint32_t block_size[2];
    uint32_t search_radius[2];
    float max_ssd;
    float max_depth_delta;
    float max_text_grad;
    uint32_t use_depth;
    uint32_t raw_mode;
} PushConstants;

static float f16_to_f32(uint16_t h) {
    uint32_t s = (uint32_t)(h & 0x8000u) << 16;
    uint32_t e = (h >> 10) & 0x1fu;
    uint32_t m = h & 0x3ffu;
    uint32_t bits;
    if (e == 0) {
        if (m == 0) bits = s;
        else {
            e = 1;
            while ((m & 0x400u) == 0) { m <<= 1; e--; }
            m &= 0x3ffu;
            bits = s | ((e + 112u) << 23) | (m << 13);
        }
    } else if (e == 31) {
        bits = s | 0x7f800000u | (m << 13);
    } else {
        bits = s | ((e + 112u) << 23) | (m << 13);
    }
    float out;
    memcpy(&out, &bits, sizeof(out));
    return out;
}

static uint32_t find_mem_type(const VkPhysicalDeviceMemoryProperties *mp, uint32_t bits, VkFlags req) {
    for (uint32_t i = 0; i < mp->memoryTypeCount; i++)
        if ((bits & (1u << i)) && (mp->memoryTypes[i].propertyFlags & req) == req) return i;
    return UINT32_MAX;
}

static int ext_has(const VkExtensionProperties *e, uint32_t n, const char *name) {
    for (uint32_t i = 0; i < n; i++)
        if (strcmp(e[i].extensionName, name) == 0) return 1;
    return 0;
}

typedef void (*PFN_vkVoid)(void);
typedef PFN_vkVoid (*PFN_gipa)(VkInstance, const char*);
typedef PFN_vkVoid (*PFN_gdpa)(VkDevice, const char*);

typedef struct { VkStructureType sType; const void *pNext; VkFlags waitPlaceholder; } _dummy_unused_t;
_Static_assert(sizeof(VkPhysicalDeviceProperties2) == 840, "VkPhysicalDeviceProperties2");
_Static_assert(sizeof(VkPhysicalDeviceFeatures2) == 240, "VkPhysicalDeviceFeatures2");
_Static_assert(sizeof(VkPhysicalDeviceMemoryProperties) == 520, "VkPhysicalDeviceMemoryProperties");
_Static_assert(sizeof(VkQueueFamilyProperties) == 24, "VkQueueFamilyProperties");
_Static_assert(sizeof(VkImageCreateInfo) == 88, "VkImageCreateInfo");
_Static_assert(sizeof(VkImageMemoryBarrier) == 72, "VkImageMemoryBarrier");
_Static_assert(sizeof(VkBufferImageCopy) == 56, "VkBufferImageCopy");
_Static_assert(sizeof(VkSamplerCreateInfo) == 80, "VkSamplerCreateInfo");
_Static_assert(sizeof(VkWriteDescriptorSet) == 64, "VkWriteDescriptorSet");
_Static_assert(sizeof(VkSubmitInfo) == 72, "VkSubmitInfo");
_Static_assert(sizeof(VkQueryPoolCreateInfo) == 32, "VkQueryPoolCreateInfo");
_Static_assert(sizeof(VkComputePipelineCreateInfo) == 96, "VkComputePipelineCreateInfo");

int main(void) {
    setvbuf(stdout, NULL, _IONBF, 0);
    setvbuf(stderr, NULL, _IONBF, 0);
    fprintf(stderr, "STAGE 1: dlopen + create instance\n");
    void *lib = dlopen("/system/lib64/libvulkan.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) { fprintf(stderr, "dlopen failed: %s\n", dlerror()); return 1; }
    PFN_gipa gipa = (PFN_gipa)dlsym(lib, "vkGetInstanceProcAddr");
    VkResult (*vkCreateInstance)(const VkInstanceCreateInfo*, const void*, VkInstance*) = (void*)gipa(NULL, "vkCreateInstance");
    VkApplicationInfo app = { 0, NULL, "qcom-bm-probe", 1, "stratos", 1, (1u<<22)|(3u<<12) };
    VkInstanceCreateInfo ici = { 1, NULL, 0, &app, 0, NULL, 0, NULL };
    VkInstance inst = NULL;
    if (vkCreateInstance(&ici, NULL, &inst) != VK_SUCCESS || !inst) { fprintf(stderr, "vkCreateInstance failed\n"); return 1; }

    void (*vkDestroyInstance)(VkInstance, const void*) = (void*)gipa(inst, "vkDestroyInstance");
    VkResult (*vkEnumPD)(VkInstance, uint32_t*, VkPhysicalDevice*) = (void*)gipa(inst, "vkEnumeratePhysicalDevices");
    VkResult (*vkEnumDE)(VkPhysicalDevice, const char*, uint32_t*, VkExtensionProperties*) = (void*)gipa(inst, "vkEnumerateDeviceExtensionProperties");
    void (*vkGP2)(VkPhysicalDevice, VkPhysicalDeviceProperties2*) = (void*)gipa(inst, "vkGetPhysicalDeviceProperties2");
    void (*vkGF2)(VkPhysicalDevice, VkPhysicalDeviceFeatures2*) = (void*)gipa(inst, "vkGetPhysicalDeviceFeatures2");
    void (*vkGMP)(VkPhysicalDevice, VkPhysicalDeviceMemoryProperties*) = (void*)gipa(inst, "vkGetPhysicalDeviceMemoryProperties");
    void (*vkGQF)(VkPhysicalDevice, uint32_t*, VkQueueFamilyProperties*) = (void*)gipa(inst, "vkGetPhysicalDeviceQueueFamilyProperties");
    VkResult (*vkCreateDevice)(VkPhysicalDevice, const VkDeviceCreateInfo*, const void*, VkDevice*) = (void*)gipa(inst, "vkCreateDevice");
    PFN_gdpa gdpa = (PFN_gdpa)gipa(inst, "vkGetDeviceProcAddr");

    uint32_t pd_n = 1; VkPhysicalDevice pd = NULL;
    vkEnumPD(inst, &pd_n, &pd);

    uint32_t de_n = 0; vkEnumDE(pd, NULL, &de_n, NULL);
    VkExtensionProperties *de = calloc(de_n, sizeof(*de));
    vkEnumDE(pd, NULL, &de_n, de);
    int has_ip1 = ext_has(de, de_n, "VK_QCOM_image_processing");
    int has_ip2 = ext_has(de, de_n, "VK_QCOM_image_processing2");
    free(de);
    if (!has_ip1 || !has_ip2) {
        fprintf(stderr, "Missing VK_QCOM_image_processing(%d)/2(%d)\n", has_ip1, has_ip2);
        vkDestroyInstance(inst, NULL);
        return 2;
    }

    VkPhysicalDeviceImageProcessingFeaturesQCOM ip1f = { 1000440000, NULL, 0, 0, 0 };
    VkPhysicalDeviceImageProcessing2FeaturesQCOM ip2f = { 1000518000, &ip1f, 0 };
    VkPhysicalDeviceFeatures2 f2; memset(&f2, 0, sizeof(f2));
    f2.sType = 1000059000; f2.pNext = &ip2f;
    vkGF2(pd, &f2);
    VkPhysicalDeviceImageProcessing2PropertiesQCOM ip2p = { 1000518001, NULL, {0,0} };
    VkPhysicalDeviceProperties2 p2; memset(&p2, 0, sizeof(p2));
    p2.sType = 1000059001; p2.pNext = &ip2p;
    vkGP2(pd, &p2);
    printf("DEVICE: %s | blockMatch=%u blockMatch2=%u maxWin=%ux%u\n",
           p2.deviceName, ip1f.textureBlockMatch, ip2f.textureBlockMatch2,
           ip2p.maxBlockMatchWindow.width, ip2p.maxBlockMatchWindow.height);
    if (!ip2f.textureBlockMatch2) { vkDestroyInstance(inst, NULL); return 2; }

    /* Extract timestampPeriod from limits (float at offset 160? read safely via raw float) */
    uint32_t qf_n = 0; vkGQF(pd, &qf_n, NULL);
    VkQueueFamilyProperties *qfs = calloc(qf_n, sizeof(*qfs));
    vkGQF(pd, &qf_n, qfs);
    uint32_t qf = 0;
    for (uint32_t i = 0; i < qf_n; i++) {
        if (qfs[i].queueFlags & 0x2u) { qf = i; break; } /* COMPUTE */
    }
    uint32_t ts_bits = qfs[qf].timestampValidBits;
    free(qfs);

    float prio = 1.0f;
    const char *exts[] = { "VK_QCOM_image_processing", "VK_QCOM_image_processing2" };
    VkDeviceQueueCreateInfo qci = { 2, NULL, 0, qf, 1, &prio };
    VkDeviceCreateInfo dci = { 3, &ip2f, 0, 1, &qci, 0, NULL, 2, exts, NULL };
    VkDevice dev = NULL;
    fprintf(stderr, "STAGE 2: create device (qf=%u ts_bits=%u)\n", qf, ts_bits);
    VkResult vr = vkCreateDevice(pd, &dci, NULL, &dev);
    if (vr != VK_SUCCESS) { fprintf(stderr, "vkCreateDevice failed: %d\n", vr); vkDestroyInstance(inst, NULL); return 3; }

    #define NEED_DEV_FN(var, name) \
        var = (void*)gdpa(dev, name); \
        if (!(var)) { fprintf(stderr, "missing device proc: %s\n", name); return 3; }
    VkResult (*vkCreateBuffer)(VkDevice, const VkBufferCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateBuffer, "vkCreateBuffer");
    void (*vkDestroyBuffer)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyBuffer, "vkDestroyBuffer");
    void (*vkGetBufMemReq)(VkDevice, VkHandle, VkMemoryRequirements*); NEED_DEV_FN(vkGetBufMemReq, "vkGetBufferMemoryRequirements");
    VkResult (*vkBindBufMem)(VkDevice, VkHandle, VkHandle, VkDeviceSize); NEED_DEV_FN(vkBindBufMem, "vkBindBufferMemory");
    VkResult (*vkCreateImage)(VkDevice, const VkImageCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateImage, "vkCreateImage");
    void (*vkDestroyImage)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyImage, "vkDestroyImage");
    void (*vkGetImgMemReq)(VkDevice, VkHandle, VkMemoryRequirements*); NEED_DEV_FN(vkGetImgMemReq, "vkGetImageMemoryRequirements");
    VkResult (*vkBindImgMem)(VkDevice, VkHandle, VkHandle, VkDeviceSize); NEED_DEV_FN(vkBindImgMem, "vkBindImageMemory");
    VkResult (*vkAllocMem)(VkDevice, const VkMemoryAllocateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkAllocMem, "vkAllocateMemory");
    void (*vkFreeMem)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkFreeMem, "vkFreeMemory");
    VkResult (*vkMapMem)(VkDevice, VkHandle, VkDeviceSize, VkDeviceSize, VkFlags, void**); NEED_DEV_FN(vkMapMem, "vkMapMemory");
    void (*vkUnmapMem)(VkDevice, VkHandle); NEED_DEV_FN(vkUnmapMem, "vkUnmapMemory");
    VkResult (*vkCreateImageView)(VkDevice, const VkImageViewCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateImageView, "vkCreateImageView");
    void (*vkDestroyImageView)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyImageView, "vkDestroyImageView");
    VkResult (*vkCreateSampler)(VkDevice, const VkSamplerCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateSampler, "vkCreateSampler");
    void (*vkDestroySampler)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroySampler, "vkDestroySampler");
    VkResult (*vkCreateShaderModule)(VkDevice, const VkShaderModuleCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateShaderModule, "vkCreateShaderModule");
    void (*vkDestroyShaderModule)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyShaderModule, "vkDestroyShaderModule");
    VkResult (*vkCreateDSL)(VkDevice, const VkDescriptorSetLayoutCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateDSL, "vkCreateDescriptorSetLayout");
    void (*vkDestroyDSL)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyDSL, "vkDestroyDescriptorSetLayout");
    VkResult (*vkCreateDP)(VkDevice, const VkDescriptorPoolCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateDP, "vkCreateDescriptorPool");
    void (*vkDestroyDP)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyDP, "vkDestroyDescriptorPool");
    VkResult (*vkAllocDS)(VkDevice, const VkDescriptorSetAllocateInfo*, VkHandle*); NEED_DEV_FN(vkAllocDS, "vkAllocateDescriptorSets");
    void (*vkUpdateDS)(VkDevice, uint32_t, const VkWriteDescriptorSet*, uint32_t, const void*); NEED_DEV_FN(vkUpdateDS, "vkUpdateDescriptorSets");
    VkResult (*vkCreatePL)(VkDevice, const VkPipelineLayoutCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreatePL, "vkCreatePipelineLayout");
    void (*vkDestroyPL)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyPL, "vkDestroyPipelineLayout");
    VkResult (*vkCreateCP)(VkDevice, VkHandle, uint32_t, const VkComputePipelineCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateCP, "vkCreateComputePipelines");
    void (*vkDestroyPipe)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyPipe, "vkDestroyPipeline");
    VkResult (*vkCreateCPool)(VkDevice, const VkCommandPoolCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateCPool, "vkCreateCommandPool");
    void (*vkDestroyCPool)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyCPool, "vkDestroyCommandPool");
    VkResult (*vkAllocCB)(VkDevice, const VkCommandBufferAllocateInfo*, VkCommandBuffer*); NEED_DEV_FN(vkAllocCB, "vkAllocateCommandBuffers");
    VkResult (*vkBeginCB)(VkCommandBuffer, const VkCommandBufferBeginInfo*); NEED_DEV_FN(vkBeginCB, "vkBeginCommandBuffer");
    VkResult (*vkEndCB)(VkCommandBuffer); NEED_DEV_FN(vkEndCB, "vkEndCommandBuffer");
    void (*vkCmdBarrier)(VkCommandBuffer, VkFlags, VkFlags, VkFlags, uint32_t, const void*, uint32_t, const void*, uint32_t, const VkImageMemoryBarrier*); NEED_DEV_FN(vkCmdBarrier, "vkCmdPipelineBarrier");
    void (*vkCmdBufToImg)(VkCommandBuffer, VkHandle, VkHandle, int32_t, uint32_t, const VkBufferImageCopy*); NEED_DEV_FN(vkCmdBufToImg, "vkCmdCopyBufferToImage");
    void (*vkCmdImgToBuf)(VkCommandBuffer, VkHandle, int32_t, VkHandle, uint32_t, const VkBufferImageCopy*); NEED_DEV_FN(vkCmdImgToBuf, "vkCmdCopyImageToBuffer");
    void (*vkCmdBindPipe)(VkCommandBuffer, int32_t, VkHandle); NEED_DEV_FN(vkCmdBindPipe, "vkCmdBindPipeline");
    void (*vkCmdBindDS)(VkCommandBuffer, int32_t, VkHandle, uint32_t, uint32_t, const VkHandle*, uint32_t, const uint32_t*); NEED_DEV_FN(vkCmdBindDS, "vkCmdBindDescriptorSets");
    void (*vkCmdPush)(VkCommandBuffer, VkHandle, VkFlags, uint32_t, uint32_t, const void*); NEED_DEV_FN(vkCmdPush, "vkCmdPushConstants");
    void (*vkCmdDispatch)(VkCommandBuffer, uint32_t, uint32_t, uint32_t); NEED_DEV_FN(vkCmdDispatch, "vkCmdDispatch");
    VkResult (*vkCreateQP)(VkDevice, const VkQueryPoolCreateInfo*, const void*, VkHandle*); NEED_DEV_FN(vkCreateQP, "vkCreateQueryPool");
    void (*vkDestroyQP)(VkDevice, VkHandle, const void*); NEED_DEV_FN(vkDestroyQP, "vkDestroyQueryPool");
    void (*vkCmdResetQP)(VkCommandBuffer, VkHandle, uint32_t, uint32_t); NEED_DEV_FN(vkCmdResetQP, "vkCmdResetQueryPool");
    void (*vkCmdWriteTS)(VkCommandBuffer, VkFlags, VkHandle, uint32_t); NEED_DEV_FN(vkCmdWriteTS, "vkCmdWriteTimestamp");
    VkResult (*vkGetQPR)(VkDevice, VkHandle, uint32_t, uint32_t, size_t, void*, VkDeviceSize, VkFlags); NEED_DEV_FN(vkGetQPR, "vkGetQueryPoolResults");
    void (*vkGetDQ)(VkDevice, uint32_t, uint32_t, VkQueue*); NEED_DEV_FN(vkGetDQ, "vkGetDeviceQueue");
    VkResult (*vkQSubmit)(VkQueue, uint32_t, const VkSubmitInfo*, VkHandle); NEED_DEV_FN(vkQSubmit, "vkQueueSubmit");
    VkResult (*vkQWait)(VkQueue); NEED_DEV_FN(vkQWait, "vkQueueWaitIdle");
    void (*vkDestroyDevice)(VkDevice, const void*); NEED_DEV_FN(vkDestroyDevice, "vkDestroyDevice");
    fprintf(stderr, "STAGE 3: alloc images/buffers/pipeline\n");

    VkPhysicalDeviceMemoryProperties mp; vkGMP(pd, &mp);
    VkQueue queue = NULL; vkGetDQ(dev, qf, 0, &queue);

    /* Create 6 images: target_luma, ref_luma (R8, exclusive BlockMatch), depth_cur, depth_prev (R32F),
     * mv_out (RG16F), and target_grad (R8, normal sampled without SAMPLE_BLOCK_MATCH_QCOM). */
    VkHandle imgs[6] = {0}, imems[6] = {0}, iviews[6] = {0};
    int32_t fmts[6] = { VK_FMT_R8_UNORM, VK_FMT_R8_UNORM, VK_FMT_R32_SFLOAT, VK_FMT_R32_SFLOAT, VK_FMT_R16G16_SFLOAT, VK_FMT_R8_UNORM };
    VkFlags usages[6] = {
        VK_IMG_USAGE_SAMPLED | VK_IMG_USAGE_TRANSFER_DST | VK_IMG_USAGE_SAMPLE_BLOCK_MATCH_QCOM,
        VK_IMG_USAGE_SAMPLED | VK_IMG_USAGE_TRANSFER_DST | VK_IMG_USAGE_SAMPLE_BLOCK_MATCH_QCOM,
        VK_IMG_USAGE_SAMPLED | VK_IMG_USAGE_TRANSFER_DST,
        VK_IMG_USAGE_SAMPLED | VK_IMG_USAGE_TRANSFER_DST,
        VK_IMG_USAGE_STORAGE | VK_IMG_USAGE_TRANSFER_SRC,
        VK_IMG_USAGE_SAMPLED | VK_IMG_USAGE_TRANSFER_DST,
    };
    for (int i = 0; i < 6; i++) {
        VkImageCreateInfo imgci = { 14, NULL, 0, VK_IMG_TYPE_2D, fmts[i], {IMG_W, IMG_H, 1}, 1, 1, 1, 0, usages[i], 0, 0, NULL, 0 };
        vr = vkCreateImage(dev, &imgci, NULL, &imgs[i]);
        if (vr != VK_SUCCESS) { fprintf(stderr, "vkCreateImage[%d] fmt=%d usage=0x%x failed: %d\n", i, fmts[i], usages[i], vr); return 4; }
        VkMemoryRequirements mr; vkGetImgMemReq(dev, imgs[i], &mr);
        uint32_t mt = find_mem_type(&mp, mr.memoryTypeBits, VK_MEM_DEVICE_LOCAL);
        VkMemoryAllocateInfo mai = { 5, NULL, mr.size, mt };
        if (vkAllocMem(dev, &mai, NULL, &imems[i]) != VK_SUCCESS) { fprintf(stderr, "alloc img %d failed\n", i); return 4; }
        vkBindImgMem(dev, imgs[i], imems[i], 0);
        VkImageViewCreateInfo vci = { 15, NULL, 0, imgs[i], VK_IMG_VIEW_2D, fmts[i], {0,0,0,0}, {1,0,1,0,1} };
        vkCreateImageView(dev, &vci, NULL, &iviews[i]);
    }

    /* Staging buffers: 2x R8 (64 KB), 1x R32F (256 KB), 1x RG16F readback (256 KB) */
    VkDeviceSize luma_sz = IMG_W * IMG_H;
    VkDeviceSize mv_sz = IMG_W * IMG_H * 4u;
    VkHandle sbufs[3] = {0}, smems[3] = {0};
    VkDeviceSize sszs[3] = { luma_sz, luma_sz, mv_sz };
    VkFlags sus[3] = { VK_BUF_USAGE_TRANSFER_SRC, VK_BUF_USAGE_TRANSFER_SRC, VK_BUF_USAGE_TRANSFER_DST };
    for (int i = 0; i < 3; i++) {
        VkBufferCreateInfo bci = { 12, NULL, 0, sszs[i], sus[i], 0, 0, NULL };
        vkCreateBuffer(dev, &bci, NULL, &sbufs[i]);
        VkMemoryRequirements mr; vkGetBufMemReq(dev, sbufs[i], &mr);
        uint32_t mt = find_mem_type(&mp, mr.memoryTypeBits, VK_MEM_HOST_VISIBLE | VK_MEM_HOST_COHERENT);
        VkMemoryAllocateInfo mai = { 5, NULL, mr.size, mt };
        vkAllocMem(dev, &mai, NULL, &smems[i]);
        vkBindBufMem(dev, sbufs[i], smems[i], 0);
    }

    /* Fill synthetic frames:
     * - Left quadrant: smooth Gaussian blobs shifted by (+4, +2) px in ref relative to target
     * - Right quadrant: high-contrast 2px cockpit digit checkerboard (triggers text-grad zero-MV guard) */
    uint8_t *t_ptr = NULL, *r_ptr = NULL;
    vkMapMem(dev, smems[0], 0, VK_WHOLE_SIZE, 0, (void**)&t_ptr);
    vkMapMem(dev, smems[1], 0, VK_WHOLE_SIZE, 0, (void**)&r_ptr);
    for (uint32_t y = 0; y < IMG_H; y++) {
        for (uint32_t x = 0; x < IMG_W; x++) {
            float vt = 0.0f, vr_val = 0.0f;
            if (x < 128) {
                /* Terrain pattern: smooth distinct 2D sinusoid + Gaussian bump */
                float tx = (float)x, ty = (float)y;
                vt = 0.5f + 0.25f * sinf(tx * 0.22f) * cosf(ty * 0.19f)
                          + 0.22f * expf(-((tx - 64.0f)*(tx - 64.0f) + (ty - 128.0f)*(ty - 128.0f)) / 90.0f);
                float rx = tx - 4.0f, ry = ty - 2.0f; /* ref shifted by (+4, +2) */
                vr_val = 0.5f + 0.25f * sinf(rx * 0.22f) * cosf(ry * 0.19f)
                              + 0.22f * expf(-((rx - 64.0f)*(rx - 64.0f) + (ry - 128.0f)*(ry - 128.0f)) / 90.0f);
            } else {
                /* Cockpit high-contrast PFD/ND digit grid */
                uint32_t cell = ((x / 2u) + (y / 2u)) & 1u;
                vt = cell ? 0.98f : 0.02f;
                vr_val = vt;
            }
            t_ptr[y * IMG_W + x] = (uint8_t)(vt * 255.0f);
            r_ptr[y * IMG_W + x] = (uint8_t)(vr_val * 255.0f);
        }
    }
    vkUnmapMem(dev, smems[0]);
    vkUnmapMem(dev, smems[1]);

    /* Gather BlockMatch sampler (needs VK_SAMPLER_CREATE_IMAGE_PROCESSING_BIT_QCOM; no Window pNext needed). */
    VkSamplerCreateInfo bm_sci = { 31, NULL, VK_SAMPLER_CREATE_IMAGE_PROCESSING_BIT_QCOM, 0, 0, 0, 2, 2, 2, 0.0f, 0, 1.0f, 0, 0, 0.0f, 0.0f, 0, 0 };
    VkHandle bm_samp = 0, lin_samp = 0;
    vr = vkCreateSampler(dev, &bm_sci, NULL, &bm_samp);
    if (vr != VK_SUCCESS) { fprintf(stderr, "vkCreateSampler(BlockMatchGatherQCOM) failed: %d\n", vr); return 5; }
    VkSamplerCreateInfo l_sci = { 31, NULL, 0, 1, 1, 0, 2, 2, 2, 0.0f, 0, 1.0f, 0, 0, 0.0f, 0.0f, 0, 0 };
    vkCreateSampler(dev, &l_sci, NULL, &lin_samp);

    VkShaderModuleCreateInfo smci = { 16, NULL, 0, sizeof(QCOM_BLOCKMATCH_MV_SPV), QCOM_BLOCKMATCH_MV_SPV };
    VkHandle sm = 0;
    if ((vr = vkCreateShaderModule(dev, &smci, NULL, &sm)) != VK_SUCCESS) { fprintf(stderr, "vkCreateShaderModule failed: %d\n", vr); return 6; }

    VkDescriptorSetLayoutBinding binds[6] = {
        { 0, VK_DESC_BLOCK_MATCH_QCOM, 1, VK_STAGE_COMPUTE, &bm_samp },
        { 1, VK_DESC_BLOCK_MATCH_QCOM, 1, VK_STAGE_COMPUTE, &bm_samp },
        { 2, VK_DESC_COMBINED_SAMPLER, 1, VK_STAGE_COMPUTE, NULL },
        { 3, VK_DESC_COMBINED_SAMPLER, 1, VK_STAGE_COMPUTE, NULL },
        { 4, VK_DESC_STORAGE_IMAGE,    1, VK_STAGE_COMPUTE, NULL },
        { 5, VK_DESC_COMBINED_SAMPLER, 1, VK_STAGE_COMPUTE, NULL },
    };
    VkDescriptorSetLayoutCreateInfo dslci = { 32, NULL, 0, 6, binds };
    VkHandle dsl = 0; vkCreateDSL(dev, &dslci, NULL, &dsl);

    VkDescriptorPoolSize psizes[3] = {
        { VK_DESC_BLOCK_MATCH_QCOM, 2 },
        { VK_DESC_COMBINED_SAMPLER, 3 },
        { VK_DESC_STORAGE_IMAGE, 1 },
    };
    VkDescriptorPoolCreateInfo dpci = { 33, NULL, 0, 1, 3, psizes };
    VkHandle dp = 0; vkCreateDP(dev, &dpci, NULL, &dp);
    VkDescriptorSetAllocateInfo dsai = { 34, NULL, dp, 1, &dsl };
    VkHandle ds = 0; vkAllocDS(dev, &dsai, &ds);

    VkDescriptorImageInfo diis[6] = {
        { bm_samp,  iviews[0], VK_LAYOUT_SHADER_RO },
        { bm_samp,  iviews[1], VK_LAYOUT_SHADER_RO },
        { lin_samp, iviews[2], VK_LAYOUT_SHADER_RO },
        { lin_samp, iviews[3], VK_LAYOUT_SHADER_RO },
        { 0,        iviews[4], VK_LAYOUT_GENERAL },
        { lin_samp, iviews[5], VK_LAYOUT_SHADER_RO },
    };
    VkWriteDescriptorSet wds[6];
    for (int i = 0; i < 6; i++) {
        memset(&wds[i], 0, sizeof(wds[i]));
        wds[i].sType = 35; wds[i].dstSet = ds; wds[i].dstBinding = (uint32_t)i;
        wds[i].descriptorCount = 1;
        wds[i].descriptorType = (i < 2) ? VK_DESC_BLOCK_MATCH_QCOM : ((i == 4) ? VK_DESC_STORAGE_IMAGE : VK_DESC_COMBINED_SAMPLER);
        wds[i].pImageInfo = &diis[i];
    }
    vkUpdateDS(dev, 6, wds, 0, NULL);

    VkPushConstantRange pcr = { VK_STAGE_COMPUTE, 0, sizeof(PushConstants) };
    VkPipelineLayoutCreateInfo plci = { 30, NULL, 0, 1, &dsl, 1, &pcr };
    VkHandle pl = 0; vkCreatePL(dev, &plci, NULL, &pl);

    VkComputePipelineCreateInfo cpci = { 29, NULL, 0, { 18, NULL, 0, VK_STAGE_COMPUTE, sm, "main", NULL }, pl, 0, -1 };
    VkHandle pipe = 0;
    vr = vkCreateCP(dev, 0, 1, &cpci, NULL, &pipe);
    if (vr != VK_SUCCESS) { fprintf(stderr, "vkCreateComputePipelines failed: %d\n", vr); return 7; }

    VkHandle qp = 0;
    if (ts_bits > 0) {
        VkQueryPoolCreateInfo qpci = { 11, NULL, 0, VK_QUERY_TYPE_TIMESTAMP, 2, 0 };
        vkCreateQP(dev, &qpci, NULL, &qp);
    }

    /* Also run raw debug dumps (raw_mode=1 -> match.xy, raw_mode=2 -> match.zw) into separate region?
     * Easiest: submit 3 tiny dispatches sequentially, reading back after each. */
    VkCommandPoolCreateInfo cpool_ci = { 39, NULL, 0, qf };
    VkHandle cpool = 0; vkCreateCPool(dev, &cpool_ci, NULL, &cpool);
    VkCommandBufferAllocateInfo cbai = { 40, NULL, cpool, 0, 1 };
    VkCommandBuffer cb = NULL; vkAllocCB(dev, &cbai, &cb);
    VkResult (*vkResetCB)(VkCommandBuffer, VkFlags); NEED_DEV_FN(vkResetCB, "vkResetCommandBuffer");
    VkBufferImageCopy bic = { 0, 0, 0, {1,0,0,1}, {0,0,0}, {IMG_W, IMG_H, 1} };

    float raw_xy[2] = {0}, raw_zw[2] = {0};
    float raw_c_xy[2] = {0}, raw_c_zw[2] = {0};
    uint32_t modes[3] = { 1u, 2u, 0u };
    for (int m = 0; m < 3; m++) {
        if (m > 0) vkResetCB(cb, 0);
        VkCommandBufferBeginInfo cbbi = { 42, NULL, 1, NULL };
        vkBeginCB(cb, &cbbi);
        if (m == 0) {
            VkImageMemoryBarrier b_init[6];
            for (int i = 0; i < 6; i++) {
                int is_tdst = (i < 2 || i == 5);
                b_init[i] = (VkImageMemoryBarrier){
                    45, NULL, 0, VK_ACCESS_TRANSFER_WRITE, VK_LAYOUT_UNDEFINED,
                    is_tdst ? VK_LAYOUT_TRANSFER_DST : (i < 4 ? VK_LAYOUT_SHADER_RO : VK_LAYOUT_GENERAL),
                    ~0u, ~0u, imgs[i], {1,0,1,0,1}
                };
            }
            vkCmdBarrier(cb, VK_PIPE_STAGE_TOP, VK_PIPE_STAGE_TRANSFER | VK_PIPE_STAGE_COMPUTE, 0, 0, NULL, 0, NULL, 6, b_init);
            vkCmdBufToImg(cb, sbufs[0], imgs[0], VK_LAYOUT_TRANSFER_DST, 1, &bic);
            vkCmdBufToImg(cb, sbufs[1], imgs[1], VK_LAYOUT_TRANSFER_DST, 1, &bic);
            vkCmdBufToImg(cb, sbufs[0], imgs[5], VK_LAYOUT_TRANSFER_DST, 1, &bic);
            VkImageMemoryBarrier b_ro[3] = {
                { 45, NULL, VK_ACCESS_TRANSFER_WRITE, VK_ACCESS_SHADER_READ, VK_LAYOUT_TRANSFER_DST, VK_LAYOUT_SHADER_RO, ~0u, ~0u, imgs[0], {1,0,1,0,1} },
                { 45, NULL, VK_ACCESS_TRANSFER_WRITE, VK_ACCESS_SHADER_READ, VK_LAYOUT_TRANSFER_DST, VK_LAYOUT_SHADER_RO, ~0u, ~0u, imgs[1], {1,0,1,0,1} },
                { 45, NULL, VK_ACCESS_TRANSFER_WRITE, VK_ACCESS_SHADER_READ, VK_LAYOUT_TRANSFER_DST, VK_LAYOUT_SHADER_RO, ~0u, ~0u, imgs[5], {1,0,1,0,1} },
            };
            vkCmdBarrier(cb, VK_PIPE_STAGE_TRANSFER, VK_PIPE_STAGE_COMPUTE, 0, 0, NULL, 0, NULL, 3, b_ro);
        } else {
            VkImageMemoryBarrier b_back = { 45, NULL, VK_ACCESS_TRANSFER_READ, VK_ACCESS_SHADER_WRITE, VK_LAYOUT_TRANSFER_SRC, VK_LAYOUT_GENERAL, ~0u, ~0u, imgs[4], {1,0,1,0,1} };
            vkCmdBarrier(cb, VK_PIPE_STAGE_TRANSFER, VK_PIPE_STAGE_COMPUTE, 0, 0, NULL, 0, NULL, 1, &b_back);
        }
        if (m == 2 && qp) { vkCmdResetQP(cb, qp, 0, 2); vkCmdWriteTS(cb, VK_PIPE_STAGE_COMPUTE, qp, 0); }
        PushConstants pc = { {IMG_W, IMG_H}, {BLOCK_SZ, BLOCK_SZ}, {SEARCH_RAD, SEARCH_RAD}, 0.15f, 0.05f, 0.35f, 0u, modes[m] };
        vkCmdBindPipe(cb, 1, pipe);
        vkCmdBindDS(cb, 1, pl, 0, 1, &ds, 0, NULL);
        vkCmdPush(cb, pl, VK_STAGE_COMPUTE, 0, sizeof(pc), &pc);
        vkCmdDispatch(cb, IMG_W / 8u, IMG_H / 8u, 1);
        if (m == 2 && qp) vkCmdWriteTS(cb, VK_PIPE_STAGE_COMPUTE, qp, 1);

        VkImageMemoryBarrier b_rb = { 45, NULL, VK_ACCESS_SHADER_WRITE, VK_ACCESS_TRANSFER_READ, VK_LAYOUT_GENERAL, VK_LAYOUT_TRANSFER_SRC, ~0u, ~0u, imgs[4], {1,0,1,0,1} };
        vkCmdBarrier(cb, VK_PIPE_STAGE_COMPUTE, VK_PIPE_STAGE_TRANSFER, 0, 0, NULL, 0, NULL, 1, &b_rb);
        vkCmdImgToBuf(cb, imgs[4], VK_LAYOUT_TRANSFER_SRC, sbufs[2], 1, &bic);
        vkEndCB(cb);

        fprintf(stderr, "STAGE 4.%d: submit raw_mode=%u\n", m, modes[m]);
        VkSubmitInfo si = { 4, NULL, 0, NULL, NULL, 1, &cb, 0, NULL };
        if ((vr = vkQSubmit(queue, 1, &si, 0)) != VK_SUCCESS) { fprintf(stderr, "vkQueueSubmit failed: %d\n", vr); return 8; }
        if ((vr = vkQWait(queue)) != VK_SUCCESS) { fprintf(stderr, "vkQueueWaitIdle failed: %d\n", vr); return 8; }

        if (m < 2) {
            uint16_t *mp2 = NULL;
            vkMapMem(dev, smems[2], 0, VK_WHOLE_SIZE, 0, (void**)&mp2);
            int ti = (128 * IMG_W + 64) * 2;
            int ci = (128 * IMG_W + 180) * 2;
            if (m == 0) {
                raw_xy[0] = f16_to_f32(mp2[ti]); raw_xy[1] = f16_to_f32(mp2[ti+1]);
                raw_c_xy[0] = f16_to_f32(mp2[ci]); raw_c_xy[1] = f16_to_f32(mp2[ci+1]);
            } else {
                raw_zw[0] = f16_to_f32(mp2[ti]); raw_zw[1] = f16_to_f32(mp2[ti+1]);
                raw_c_zw[0] = f16_to_f32(mp2[ci]); raw_c_zw[1] = f16_to_f32(mp2[ci+1]);
            }
            vkUnmapMem(dev, smems[2]);
        }
    }
    printf("RAW_TERRAIN(64,128): norm_ssd=%.5f raw_ssd=%.5f unguarded_mv=(%.2f, %.2f)\n",
           raw_xy[0], raw_xy[1], raw_zw[0], raw_zw[1]);
    printf("RAW_COCKPIT(180,128): norm_ssd=%.5f raw_ssd=%.5f unguarded_mv=(%.2f, %.2f)\n",
           raw_c_xy[0], raw_c_xy[1], raw_c_zw[0], raw_c_zw[1]);

    if (qp) {
        uint64_t ts[2] = {0, 0};
        if (vkGetQPR(dev, qp, 0, 2, sizeof(ts), ts, sizeof(uint64_t), 3) == VK_SUCCESS) {
            /* timestampPeriod is at offset 0x2a8? Safe generic report in raw ticks + nominal 52.083ns (19.2MHz QCOM) */
            uint64_t dt = ts[1] >= ts[0] ? (ts[1] - ts[0]) : 0;
            printf("GPU_TIMESTAMP_TICKS: %llu (at 19.2MHz ~ %.1f us)\n",
                   (unsigned long long)dt, (double)dt / 19.2);
        }
    }

    uint16_t *mv_ptr = NULL;
    vkMapMem(dev, smems[2], 0, VK_WHOLE_SIZE, 0, (void**)&mv_ptr);
    /* Sample terrain center (64, 128) and cockpit guard region (180, 128) */
    int tx = 64, ty = 128;
    float mvx = f16_to_f32(mv_ptr[(ty * IMG_W + tx) * 2 + 0]);
    float mvy = f16_to_f32(mv_ptr[(ty * IMG_W + tx) * 2 + 1]);
    int terrain_ok = 0, terrain_tot = 0;
    for (int y = 112; y < 144; y++) {
        for (int x = 48; x < 80; x++) {
            float dx = f16_to_f32(mv_ptr[(y * IMG_W + x) * 2 + 0]);
            float dy = f16_to_f32(mv_ptr[(y * IMG_W + x) * 2 + 1]);
            terrain_tot++;
            if (fabsf(dx - 4.0f) <= 1.0f && fabsf(dy - 2.0f) <= 1.0f) terrain_ok++;
        }
    }
    int cockpit_zero = 0, cockpit_tot = 0;
    for (int y = 100; y < 156; y++) {
        for (int x = 152; x < 208; x++) {
            float dx = f16_to_f32(mv_ptr[(y * IMG_W + x) * 2 + 0]);
            float dy = f16_to_f32(mv_ptr[(y * IMG_W + x) * 2 + 1]);
            cockpit_tot++;
            if (dx == 0.0f && dy == 0.0f) cockpit_zero++;
        }
    }
    printf("TERRAIN_CENTER(64,128): mv=(%.2f, %.2f) expected=(+4.00, +2.00) | match_32x32=%d/%d (%.1f%%)\n",
           mvx, mvy, terrain_ok, terrain_tot, 100.0 * terrain_ok / terrain_tot);
    printf("COCKPIT_DIGITS(152..208,100..156): zero_mv_fallback=%d/%d (%.1f%%)\n",
           cockpit_zero, cockpit_tot, 100.0 * cockpit_zero / cockpit_tot);
    vkUnmapMem(dev, smems[2]);

    /* Cleanup */
    if (qp) vkDestroyQP(dev, qp, NULL);
    vkDestroyCPool(dev, cpool, NULL);
    vkDestroyPipe(dev, pipe, NULL);
    vkDestroyPL(dev, pl, NULL);
    vkDestroyDP(dev, dp, NULL);
    vkDestroyDSL(dev, dsl, NULL);
    vkDestroyShaderModule(dev, sm, NULL);
    vkDestroySampler(dev, bm_samp, NULL);
    vkDestroySampler(dev, lin_samp, NULL);
    for (int i = 0; i < 3; i++) { vkDestroyBuffer(dev, sbufs[i], NULL); vkFreeMem(dev, smems[i], NULL); }
    for (int i = 0; i < 6; i++) { vkDestroyImageView(dev, iviews[i], NULL); vkDestroyImage(dev, imgs[i], NULL); vkFreeMem(dev, imems[i], NULL); }
    vkDestroyDevice(dev, NULL);
    vkDestroyInstance(inst, NULL);
    dlclose(lib);
    printf("PROBE_PASS\n");
    return 0;
}
