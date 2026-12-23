/*
 * qcom_spacewarp_mv.c — Dynamic Adreno 840 VK_QCOM_image_processing2 loader
 * & cockpit-safe confidence gate for PICO XR_FB_space_warp.
 */
#include "qcom_spacewarp_mv.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

int stratos_mv_confidence_gate(const struct stratos_mv_gate_params *params,
                               float ssd,
                               float luma_grad,
                               float depth_cur,
                               float depth_prev,
                               float raw_dx,
                               float raw_dy,
                               float *out_dx,
                               float *out_dy) {
    if (!params || !out_dx || !out_dy) return 0;
    if (ssd > params->max_ssd || luma_grad > params->max_text_grad ||
        (params->use_depth && fabsf(depth_cur - depth_prev) > params->max_depth_delta)) {
        *out_dx = 0.0f;
        *out_dy = 0.0f;
        return 0;
    }
    *out_dx = raw_dx;
    *out_dy = raw_dy;
    return 1;
}

int stratos_spacewarp_validate_params(const struct stratos_spacewarp_params *p) {
    if (!p || !p->enabled) return -1;
    if (!(p->near_z > 0.0f) || !(p->far_z > 0.0f) || p->near_z == p->far_z) return -1;
    if (p->min_depth < 0.0f || p->min_depth > 1.0f) return -1;
    if (p->max_depth < 0.0f || p->max_depth > 1.0f) return -1;
    if (p->min_depth > p->max_depth) return -1;
    if (p->mv_width == 0 || p->mv_height == 0) return -1;
    return 0;
}

int stratos_qcom_mv_env_enabled(void) {
    const char *v = getenv("STRATOS_XR_SPACEWARP");
    return v && v[0] == '1' && v[1] == '\0';
}

struct stratos_qcom_mv_ctx {
    uint32_t width;
    uint32_t height;
    uint32_t block_size;
    uint32_t search_radius;
    uint32_t max_window;
    uint32_t ready;
#ifdef ANDROID
    void *vk_lib;
    void *instance;
    void *phys_dev;
    void *device;
    void *queue;
    void *pipeline;
    void *pipeline_layout;
    void *desc_layout;
    void *shader_module;
    void *bm_sampler;
    void *lin_sampler;
    void (*destroy_device)(void *, const void *);
    void (*destroy_instance)(void *, const void *);
    void (*destroy_pipeline)(void *, void *, const void *);
    void (*destroy_pipeline_layout)(void *, void *, const void *);
    void (*destroy_desc_layout)(void *, void *, const void *);
    void (*destroy_shader_module)(void *, void *, const void *);
    void (*destroy_sampler)(void *, void *, const void *);
#endif
};

#ifdef ANDROID
#include <dlfcn.h>
#include <stdio.h>
#include "qcom_blockmatch_mv_spv.h"

typedef uint32_t VkFlags;
typedef uint32_t VkBool32;
typedef int32_t  VkResult;
typedef int32_t  VkStructureType;
typedef void*    VkInstance;
typedef void*    VkPhysicalDevice;
typedef void*    VkDevice;
typedef void*    VkQueue;
typedef uint64_t VkHandle64;
typedef struct { uint32_t width, height; } VkExtent2D;
typedef struct { char extensionName[256]; uint32_t specVersion; } VkExtensionProperties;
typedef struct { VkStructureType sType; const void *pNext; const char *pApplicationName; uint32_t applicationVersion; const char *pEngineName; uint32_t engineVersion; uint32_t apiVersion; } VkApplicationInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; const VkApplicationInfo *pApplicationInfo; uint32_t enabledLayerCount; const char *const *ppEnabledLayerNames; uint32_t enabledExtensionCount; const char *const *ppEnabledExtensionNames; } VkInstanceCreateInfo;
typedef struct { VkStructureType sType; void *pNext; VkBool32 f[55]; } VkPhysicalDeviceFeatures2;
typedef struct { VkStructureType sType; void *pNext; VkBool32 textureBlockMatch2; } VkPhysicalDeviceImageProcessing2FeaturesQCOM;
typedef struct { VkStructureType sType; void *pNext; VkExtent2D maxBlockMatchWindow; } VkPhysicalDeviceImageProcessing2PropertiesQCOM;
typedef struct { VkStructureType sType; void *pNext; VkBool32 textureSampleWeighted, textureBoxFilter, textureBlockMatch; } VkPhysicalDeviceImageProcessingFeaturesQCOM;
typedef struct { VkStructureType sType; void *pNext; uint8_t pad[1024]; } VkPhysicalDeviceProperties2;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t queueFamilyIndex; uint32_t queueCount; const float *pQueuePriorities; } VkDeviceQueueCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t queueCreateInfoCount; const VkDeviceQueueCreateInfo *pQueueCreateInfos; uint32_t enabledLayerCount; const char *const *ppEnabledLayerNames; uint32_t enabledExtensionCount; const char *const *ppEnabledExtensionNames; const void *pEnabledFeatures; } VkDeviceCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; size_t codeSize; const uint32_t *pCode; } VkShaderModuleCreateInfo;
typedef struct { uint32_t binding; int32_t descriptorType; uint32_t descriptorCount; VkFlags stageFlags; const void *pImmutableSamplers; } VkDescriptorSetLayoutBinding;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t bindingCount; const VkDescriptorSetLayoutBinding *pBindings; } VkDescriptorSetLayoutCreateInfo;
typedef struct { VkFlags stageFlags; uint32_t offset; uint32_t size; } VkPushConstantRange;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t setLayoutCount; const VkHandle64 *pSetLayouts; uint32_t pushConstantRangeCount; const VkPushConstantRange *pPushConstantRanges; } VkPipelineLayoutCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; VkFlags stage; VkHandle64 module; const char *pName; const void *pSpecializationInfo; } VkPipelineShaderStageCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; VkPipelineShaderStageCreateInfo stage; VkHandle64 layout; VkHandle64 basePipelineHandle; int32_t basePipelineIndex; } VkComputePipelineCreateInfo;

typedef void (*PFN_vkVoidFunction)(void);
typedef PFN_vkVoidFunction (*PFN_vkGetInstanceProcAddr)(VkInstance, const char*);
typedef PFN_vkVoidFunction (*PFN_vkGetDeviceProcAddr)(VkDevice, const char*);
typedef VkResult (*PFN_vkCreateInstance)(const VkInstanceCreateInfo*, const void*, VkInstance*);
typedef VkResult (*PFN_vkEnumeratePhysicalDevices)(VkInstance, uint32_t*, VkPhysicalDevice*);
typedef VkResult (*PFN_vkEnumerateDeviceExtensionProperties)(VkPhysicalDevice, const char*, uint32_t*, VkExtensionProperties*);
typedef void (*PFN_vkGetPhysicalDeviceFeatures2)(VkPhysicalDevice, VkPhysicalDeviceFeatures2*);
typedef void (*PFN_vkGetPhysicalDeviceProperties2)(VkPhysicalDevice, VkPhysicalDeviceProperties2*);
typedef VkResult (*PFN_vkCreateDevice)(VkPhysicalDevice, const VkDeviceCreateInfo*, const void*, VkDevice*);
typedef VkResult (*PFN_vkCreateShaderModule)(VkDevice, const VkShaderModuleCreateInfo*, const void*, VkHandle64*);
typedef VkResult (*PFN_vkCreateDescriptorSetLayout)(VkDevice, const VkDescriptorSetLayoutCreateInfo*, const void*, VkHandle64*);
typedef VkResult (*PFN_vkCreatePipelineLayout)(VkDevice, const VkPipelineLayoutCreateInfo*, const void*, VkHandle64*);
typedef VkResult (*PFN_vkCreateComputePipelines)(VkDevice, VkHandle64, uint32_t, const VkComputePipelineCreateInfo*, const void*, VkHandle64*);

#define VK_S_APP_INFO 0
#define VK_S_INST_CI 1
#define VK_S_DEV_Q_CI 2
#define VK_S_DEV_CI 3
#define VK_S_SHADER_CI 16
#define VK_S_PIPELINE_STAGE 18
#define VK_S_COMPUTE_CI 29
#define VK_S_PIPELINE_LAYOUT_CI 30
#define VK_S_DESC_LAYOUT_CI 32
#define VK_S_FEATURES2 1000059000
#define VK_S_PROPS2 1000059001
#define VK_S_IP1_FEATS 1000440000
#define VK_S_IP2_FEATS 1000518000
#define VK_S_IP2_PROPS 1000518001
#define VK_DESC_COMBINED_SAMPLER 1
#define VK_DESC_STORAGE_IMAGE 3
#define VK_DESC_BLOCK_MATCH_QCOM 1000440001
#define VK_STAGE_COMPUTE 0x20u

static int ext_present(const VkExtensionProperties *e, uint32_t n, const char *name) {
    for (uint32_t i = 0; i < n; i++)
        if (strcmp(e[i].extensionName, name) == 0) return 1;
    return 0;
}

struct stratos_qcom_mv_ctx *stratos_qcom_mv_create(uint32_t width, uint32_t height,
                                                   uint32_t block_size, uint32_t search_radius) {
    if (width == 0 || height == 0 || block_size == 0) return NULL;
    uint32_t win = 2u * search_radius + 1u;
    if (win > STRATOS_QCOM_MAX_BM_WINDOW) return NULL;

    struct stratos_qcom_mv_ctx *ctx = calloc(1, sizeof(*ctx));
    if (!ctx) return NULL;
    ctx->width = width;
    ctx->height = height;
    ctx->block_size = block_size;
    ctx->search_radius = search_radius;

    ctx->vk_lib = dlopen("/system/lib64/libvulkan.so", RTLD_NOW | RTLD_LOCAL);
    if (!ctx->vk_lib) { free(ctx); return NULL; }

    PFN_vkGetInstanceProcAddr gipa = (PFN_vkGetInstanceProcAddr)dlsym(ctx->vk_lib, "vkGetInstanceProcAddr");
    PFN_vkCreateInstance create_inst = gipa ? (PFN_vkCreateInstance)gipa(NULL, "vkCreateInstance") : NULL;
    if (!create_inst) { stratos_qcom_mv_destroy(ctx); return NULL; }

    VkApplicationInfo app = { VK_S_APP_INFO, NULL, "stratos-qcom-mv", 1, "stratos", 1, (1u << 22) | (3u << 12) };
    VkInstanceCreateInfo ici = { VK_S_INST_CI, NULL, 0, &app, 0, NULL, 0, NULL };
    VkInstance inst = NULL;
    if (create_inst(&ici, NULL, &inst) != 0 || !inst) { stratos_qcom_mv_destroy(ctx); return NULL; }
    ctx->instance = inst;
    ctx->destroy_instance = (void (*)(void *, const void *))gipa(inst, "vkDestroyInstance");

    PFN_vkEnumeratePhysicalDevices enum_pd = (PFN_vkEnumeratePhysicalDevices)gipa(inst, "vkEnumeratePhysicalDevices");
    PFN_vkEnumerateDeviceExtensionProperties enum_de = (PFN_vkEnumerateDeviceExtensionProperties)gipa(inst, "vkEnumerateDeviceExtensionProperties");
    PFN_vkGetPhysicalDeviceFeatures2 gf2 = (PFN_vkGetPhysicalDeviceFeatures2)gipa(inst, "vkGetPhysicalDeviceFeatures2");
    PFN_vkGetPhysicalDeviceProperties2 gp2 = (PFN_vkGetPhysicalDeviceProperties2)gipa(inst, "vkGetPhysicalDeviceProperties2");
    PFN_vkCreateDevice create_dev = (PFN_vkCreateDevice)gipa(inst, "vkCreateDevice");
    PFN_vkGetDeviceProcAddr gdpa = (PFN_vkGetDeviceProcAddr)gipa(inst, "vkGetDeviceProcAddr");

    uint32_t pd_n = 0;
    if (!enum_pd || enum_pd(inst, &pd_n, NULL) != 0 || pd_n == 0) { stratos_qcom_mv_destroy(ctx); return NULL; }
    VkPhysicalDevice pd = NULL;
    pd_n = 1;
    enum_pd(inst, &pd_n, &pd);
    ctx->phys_dev = pd;

    uint32_t de_n = 0;
    if (!enum_de || enum_de(pd, NULL, &de_n, NULL) != 0 || de_n == 0) { stratos_qcom_mv_destroy(ctx); return NULL; }
    VkExtensionProperties *de = calloc(de_n, sizeof(*de));
    if (!de) { stratos_qcom_mv_destroy(ctx); return NULL; }
    enum_de(pd, NULL, &de_n, de);
    int ok_ext = ext_present(de, de_n, "VK_QCOM_image_processing") &&
                 ext_present(de, de_n, "VK_QCOM_image_processing2");
    free(de);
    if (!ok_ext || !gf2 || !gp2 || !create_dev || !gdpa) { stratos_qcom_mv_destroy(ctx); return NULL; }

    VkPhysicalDeviceImageProcessingFeaturesQCOM ip1f = { VK_S_IP1_FEATS, NULL, 0, 0, 0 };
    VkPhysicalDeviceImageProcessing2FeaturesQCOM ip2f = { VK_S_IP2_FEATS, &ip1f, 0 };
    VkPhysicalDeviceFeatures2 f2 = { VK_S_FEATURES2, &ip2f };
    gf2(pd, &f2);
    if (!ip1f.textureBlockMatch || !ip2f.textureBlockMatch2) { stratos_qcom_mv_destroy(ctx); return NULL; }

    VkPhysicalDeviceImageProcessing2PropertiesQCOM ip2p = { VK_S_IP2_PROPS, NULL, {0, 0} };
    VkPhysicalDeviceProperties2 p2 = { VK_S_PROPS2, &ip2p };
    gp2(pd, &p2);
    ctx->max_window = ip2p.maxBlockMatchWindow.width < ip2p.maxBlockMatchWindow.height
                      ? ip2p.maxBlockMatchWindow.width : ip2p.maxBlockMatchWindow.height;
    if (ctx->max_window < win) { stratos_qcom_mv_destroy(ctx); return NULL; }

    float prio = 1.0f;
    const char *exts[] = { "VK_QCOM_image_processing", "VK_QCOM_image_processing2" };
    VkDeviceQueueCreateInfo qci = { VK_S_DEV_Q_CI, NULL, 0, 0, 1, &prio };
    VkDeviceCreateInfo dci = { VK_S_DEV_CI, &ip2f, 0, 1, &qci, 0, NULL, 2, exts, NULL };
    VkDevice dev = NULL;
    if (create_dev(pd, &dci, NULL, &dev) != 0 || !dev) { stratos_qcom_mv_destroy(ctx); return NULL; }
    ctx->device = dev;
    ctx->destroy_device = (void (*)(void *, const void *))gdpa(dev, "vkDestroyDevice");
    ctx->destroy_pipeline = (void (*)(void *, void *, const void *))gdpa(dev, "vkDestroyPipeline");
    ctx->destroy_pipeline_layout = (void (*)(void *, void *, const void *))gdpa(dev, "vkDestroyPipelineLayout");
    ctx->destroy_desc_layout = (void (*)(void *, void *, const void *))gdpa(dev, "vkDestroyDescriptorSetLayout");
    ctx->destroy_shader_module = (void (*)(void *, void *, const void *))gdpa(dev, "vkDestroyShaderModule");

    PFN_vkCreateShaderModule csm = (PFN_vkCreateShaderModule)gdpa(dev, "vkCreateShaderModule");
    PFN_vkCreateDescriptorSetLayout cdsl = (PFN_vkCreateDescriptorSetLayout)gdpa(dev, "vkCreateDescriptorSetLayout");
    PFN_vkCreatePipelineLayout cpl = (PFN_vkCreatePipelineLayout)gdpa(dev, "vkCreatePipelineLayout");
    PFN_vkCreateComputePipelines ccp = (PFN_vkCreateComputePipelines)gdpa(dev, "vkCreateComputePipelines");

    VkShaderModuleCreateInfo smci = { VK_S_SHADER_CI, NULL, 0, sizeof(QCOM_BLOCKMATCH_MV_SPV), QCOM_BLOCKMATCH_MV_SPV };
    VkHandle64 sm = 0;
    if (!csm || csm(dev, &smci, NULL, &sm) != 0) { stratos_qcom_mv_destroy(ctx); return NULL; }
    ctx->shader_module = (void *)(uintptr_t)sm;

    VkDescriptorSetLayoutBinding binds[6] = {
        { 0, VK_DESC_BLOCK_MATCH_QCOM, 1, VK_STAGE_COMPUTE, NULL },
        { 1, VK_DESC_BLOCK_MATCH_QCOM, 1, VK_STAGE_COMPUTE, NULL },
        { 2, VK_DESC_COMBINED_SAMPLER, 1, VK_STAGE_COMPUTE, NULL },
        { 3, VK_DESC_COMBINED_SAMPLER, 1, VK_STAGE_COMPUTE, NULL },
        { 4, VK_DESC_STORAGE_IMAGE,    1, VK_STAGE_COMPUTE, NULL },
        { 5, VK_DESC_COMBINED_SAMPLER, 1, VK_STAGE_COMPUTE, NULL },
    };
    VkDescriptorSetLayoutCreateInfo dslci = { VK_S_DESC_LAYOUT_CI, NULL, 0, 6, binds };
    VkHandle64 dsl = 0;
    if (!cdsl || cdsl(dev, &dslci, NULL, &dsl) != 0) { stratos_qcom_mv_destroy(ctx); return NULL; }
    ctx->desc_layout = (void *)(uintptr_t)dsl;

    VkPushConstantRange pcr = { VK_STAGE_COMPUTE, 0, 44 };
    VkPipelineLayoutCreateInfo plci = { VK_S_PIPELINE_LAYOUT_CI, NULL, 0, 1, &dsl, 1, &pcr };
    VkHandle64 pl = 0;
    if (!cpl || cpl(dev, &plci, NULL, &pl) != 0) { stratos_qcom_mv_destroy(ctx); return NULL; }
    ctx->pipeline_layout = (void *)(uintptr_t)pl;

    VkComputePipelineCreateInfo cpci = {
        VK_S_COMPUTE_CI, NULL, 0,
        { VK_S_PIPELINE_STAGE, NULL, 0, VK_STAGE_COMPUTE, sm, "main", NULL },
        pl, 0, -1
    };
    VkHandle64 pipe = 0;
    if (!ccp || ccp(dev, 0, 1, &cpci, NULL, &pipe) != 0) { stratos_qcom_mv_destroy(ctx); return NULL; }
    ctx->pipeline = (void *)(uintptr_t)pipe;
    ctx->ready = 1;
    return ctx;
}

void stratos_qcom_mv_destroy(struct stratos_qcom_mv_ctx *ctx) {
    if (!ctx) return;
    if (ctx->device) {
        if (ctx->pipeline && ctx->destroy_pipeline) ctx->destroy_pipeline(ctx->device, ctx->pipeline, NULL);
        if (ctx->pipeline_layout && ctx->destroy_pipeline_layout) ctx->destroy_pipeline_layout(ctx->device, ctx->pipeline_layout, NULL);
        if (ctx->desc_layout && ctx->destroy_desc_layout) ctx->destroy_desc_layout(ctx->device, ctx->desc_layout, NULL);
        if (ctx->shader_module && ctx->destroy_shader_module) ctx->destroy_shader_module(ctx->device, ctx->shader_module, NULL);
        if (ctx->destroy_device) ctx->destroy_device(ctx->device, NULL);
    }
    if (ctx->instance && ctx->destroy_instance) ctx->destroy_instance(ctx->instance, NULL);
    if (ctx->vk_lib) dlclose(ctx->vk_lib);
    free(ctx);
}
#else
struct stratos_qcom_mv_ctx *stratos_qcom_mv_create(uint32_t width, uint32_t height,
                                                   uint32_t block_size, uint32_t search_radius) {
    (void)width; (void)height; (void)block_size; (void)search_radius;
    return NULL;
}
void stratos_qcom_mv_destroy(struct stratos_qcom_mv_ctx *ctx) { free(ctx); }
#endif

uint32_t stratos_qcom_mv_max_window(const struct stratos_qcom_mv_ctx *ctx) {
    return ctx ? ctx->max_window : 0u;
}

uint32_t stratos_qcom_mv_ready(const struct stratos_qcom_mv_ctx *ctx) {
    return ctx ? ctx->ready : 0u;
}
