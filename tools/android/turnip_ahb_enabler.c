// SPDX-License-Identifier: MIT
// Bionic LD_PRELOAD shim that enables Android AHB + sync_fd interop extensions on Turnip VkDevice
// when STRATOS_XR_AHB=1, and exports stratos_turnip_get_last_device() for stratos_xr.so.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef __ANDROID__
#include <android/log.h>
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, "StratosTurnipAHB", __VA_ARGS__)
#else
#define LOGI(...) ((void)0)
#endif

#ifdef __ANDROID__
// Never interpose on Vulkan's internal dispatch or the AdrenoTools ICD.
#define vkGetInstanceProcAddr sxr_loader_gipa
#define vk_icdGetInstanceProcAddr sxr_icd_gipa
#define vkCreateDevice sxr_loader_create
#endif

// Minimal ABI-compatible Vulkan declarations so this shim builds cleanly without external Vulkan headers.
typedef int32_t VkResult;
typedef uint32_t VkBool32;
typedef uint32_t VkFlags;
typedef void *VkInstance;
typedef void *VkPhysicalDevice;
typedef void *VkDevice;
typedef void (*PFN_vkVoidFunction)(void);

#define VK_SUCCESS 0
#define VK_MAX_EXTENSION_NAME_SIZE 256

typedef struct VkExtensionProperties {
    char extensionName[VK_MAX_EXTENSION_NAME_SIZE];
    uint32_t specVersion;
} VkExtensionProperties;

typedef struct VkDeviceCreateInfo {
    uint32_t sType;
    const void *pNext;
    VkFlags flags;
    uint32_t queueCreateInfoCount;
    const void *pQueueCreateInfos;
    uint32_t enabledLayerCount;
    const char *const *ppEnabledLayerNames;
    uint32_t enabledExtensionCount;
    const char *const *ppEnabledExtensionNames;
    const void *pEnabledFeatures;
} VkDeviceCreateInfo;

typedef PFN_vkVoidFunction (*PFN_vkGetInstanceProcAddr)(VkInstance instance, const char *pName);
typedef PFN_vkVoidFunction (*PFN_vkGetDeviceProcAddr)(VkDevice device, const char *pName);
typedef VkResult (*PFN_vkEnumerateDeviceExtensionProperties)(
    VkPhysicalDevice physicalDevice, const char *pLayerName,
    uint32_t *pPropertyCount, VkExtensionProperties *pProperties);
typedef VkResult (*PFN_vkCreateDevice)(
    VkPhysicalDevice physicalDevice, const VkDeviceCreateInfo *pCreateInfo,
    const void *pAllocator, VkDevice *pDevice);

typedef void *(*PFN_dlsym)(void *handle, const char *symbol);

static const char *const kRequiredAhbExts[] = {
    "VK_ANDROID_external_memory_android_hardware_buffer",
    "VK_EXT_queue_family_foreign",
    "VK_KHR_external_semaphore_fd",
    "VK_KHR_external_memory_fd",
};
static const uint32_t kRequiredAhbExtCount = 4;

static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static PFN_dlsym g_real_dlsym = NULL;
static PFN_vkGetInstanceProcAddr g_real_gipa = NULL;
static PFN_vkGetInstanceProcAddr g_real_icd_gipa = NULL;
/* The loader may query the ICD while returning its own entry points.
 * Never call an ICD function with a loader's physical device or vice versa. */
struct create_dispatch {
    VkInstance instance;
    PFN_vkGetInstanceProcAddr gipa;
    PFN_vkCreateDevice create;
};
static struct create_dispatch g_loader, g_icd;
static PFN_vkCreateDevice g_direct_create;

static VkInstance g_last_instance = NULL;
static VkPhysicalDevice g_last_phys = NULL;
static VkDevice g_last_device = NULL;
static PFN_vkGetDeviceProcAddr g_last_gdpa = NULL;
static uint32_t g_last_injected_count = 0;

static int ahb_enabled(void) {
    const char *v = getenv("STRATOS_XR_AHB");
    return v && v[0] == '1' && v[1] == '\0';
}

#if defined(__clang__) || defined(__GNUC__)
#define STRATOS_NO_SANITIZE __attribute__((no_sanitize("address", "undefined")))
#else
#define STRATOS_NO_SANITIZE
#endif

STRATOS_NO_SANITIZE
static PFN_dlsym get_real_dlsym(void) {
    PFN_dlsym fn = __atomic_load_n(&g_real_dlsym, __ATOMIC_ACQUIRE);
    if (fn) {
        return fn;
    }
#if defined(__ANDROID__)
    fn = (PFN_dlsym)dlvsym(RTLD_NEXT, "dlsym", "LIBC");
    if (!fn) {
        void *libdl = dlopen("libdl.so", RTLD_NOW | RTLD_NOLOAD);
        if (libdl) {
            fn = (PFN_dlsym)dlvsym(libdl, "dlsym", "LIBC");
            dlclose(libdl);
        }
    }
#elif defined(__aarch64__)
    fn = (PFN_dlsym)dlvsym(RTLD_NEXT, "dlsym", "GLIBC_2.17");
    if (!fn) {
        fn = (PFN_dlsym)dlvsym(RTLD_NEXT, "dlsym", "GLIBC_2.34");
    }
#else
    fn = (PFN_dlsym)dlvsym(RTLD_NEXT, "dlsym", "GLIBC_2.2.5");
    if (!fn) {
        fn = (PFN_dlsym)dlvsym(RTLD_NEXT, "dlsym", "GLIBC_2.34");
    }
#endif
    if (fn) {
        __atomic_store_n(&g_real_dlsym, fn, __ATOMIC_RELEASE);
    }
    return fn;
}

static PFN_vkGetInstanceProcAddr get_real_gipa(void) {
    PFN_vkGetInstanceProcAddr fn = __atomic_load_n(&g_real_gipa, __ATOMIC_ACQUIRE);
    if (fn) {
        return fn;
    }
    PFN_dlsym rd = get_real_dlsym();
    if (rd) {
        fn = (PFN_vkGetInstanceProcAddr)rd(RTLD_NEXT, "vkGetInstanceProcAddr");
        if (fn) {
            __atomic_store_n(&g_real_gipa, fn, __ATOMIC_RELEASE);
        }
    }
    return fn;
}

static int ext_list_contains(const char *const *list, uint32_t count, const char *name) {
    for (uint32_t i = 0; i < count; ++i) {
        if (list[i] && strcmp(list[i], name) == 0) {
            return 1;
        }
    }
    return 0;
}

static int ext_props_contains(const VkExtensionProperties *props, uint32_t count, const char *name) {
    for (uint32_t i = 0; i < count; ++i) {
        if (strncmp(props[i].extensionName, name, VK_MAX_EXTENSION_NAME_SIZE) == 0) {
            return 1;
        }
    }
    return 0;
}

static VkResult wrapped_create_device_impl(
    VkPhysicalDevice physicalDevice,
    const VkDeviceCreateInfo *pCreateInfo,
    const void *pAllocator,
    VkDevice *pDevice,
    PFN_vkCreateDevice next_create,
    PFN_vkGetInstanceProcAddr gipa, VkInstance inst) {
    if (!next_create) {
        return -1;
    }
    if (!ahb_enabled() || !pCreateInfo) {
        return next_create(physicalDevice, pCreateInfo, pAllocator, pDevice);
    }

    PFN_vkEnumerateDeviceExtensionProperties enum_ext = NULL;
    if (gipa) {
        enum_ext = (PFN_vkEnumerateDeviceExtensionProperties)gipa(inst, "vkEnumerateDeviceExtensionProperties");
    }

    VkDeviceCreateInfo patched = *pCreateInfo;
    const char **merged = NULL;
    uint32_t injected = 0;

    if (enum_ext && physicalDevice) {
        uint32_t avail_count = 0;
        if (enum_ext(physicalDevice, NULL, &avail_count, NULL) == VK_SUCCESS && avail_count > 0) {
            VkExtensionProperties *avail = (VkExtensionProperties *)calloc(avail_count, sizeof(*avail));
            if (avail && enum_ext(physicalDevice, NULL, &avail_count, avail) == VK_SUCCESS) {
                uint32_t orig_count = pCreateInfo->enabledExtensionCount;
                merged = (const char **)calloc(orig_count + kRequiredAhbExtCount, sizeof(*merged));
                if (merged) {
                    if (orig_count > 0 && pCreateInfo->ppEnabledExtensionNames) {
                        memcpy(merged, pCreateInfo->ppEnabledExtensionNames, orig_count * sizeof(*merged));
                    }
                    uint32_t out_count = orig_count;
                    for (uint32_t i = 0; i < kRequiredAhbExtCount; ++i) {
                        const char *req = kRequiredAhbExts[i];
                        LOGI("device extension %s: advertised=%d", req, ext_props_contains(avail, avail_count, req));
                        if (!ext_list_contains(merged, out_count, req) &&
                            ext_props_contains(avail, avail_count, req)) {
                            merged[out_count++] = req;
                            injected++;
                        }
                    }
                    patched.enabledExtensionCount = out_count;
                    patched.ppEnabledExtensionNames = merged;
                }
            }
            free(avail);
        }
    }

    VkResult res = next_create(physicalDevice, &patched, pAllocator, pDevice);
    free(merged);

    if (res != VK_SUCCESS)
        LOGI("vkCreateDevice failed: %d (injected %u extensions)", res, injected);
    if (res == VK_SUCCESS && pDevice && *pDevice) {
        PFN_vkGetDeviceProcAddr gdpa = gipa ? (PFN_vkGetDeviceProcAddr)gipa(inst, "vkGetDeviceProcAddr") : NULL;
        pthread_mutex_lock(&g_lock);
        g_last_instance = inst;
        g_last_phys = physicalDevice;
        g_last_device = *pDevice;
        g_last_gdpa = gdpa;
        g_last_injected_count = injected;
        pthread_mutex_unlock(&g_lock);
        LOGI("Captured Turnip VkDevice=%p (injected %u AHB/FD extensions)", *pDevice, injected);
    }
    return res;
}

static VkResult create_from_dispatch(const struct create_dispatch *dispatch, VkPhysicalDevice physical,
                                     const VkDeviceCreateInfo *info, const void *allocator, VkDevice *device) {
    pthread_mutex_lock(&g_lock);
    struct create_dispatch current = *dispatch;
    pthread_mutex_unlock(&g_lock);
    return wrapped_create_device_impl(physical, info, allocator, device, current.create,
                                      current.gipa, current.instance);
}

static VkResult create_loader(VkPhysicalDevice physical, const VkDeviceCreateInfo *info,
                              const void *allocator, VkDevice *device) {
    return create_from_dispatch(&g_loader, physical, info, allocator, device);
}

static VkResult create_icd(VkPhysicalDevice physical, const VkDeviceCreateInfo *info,
                           const void *allocator, VkDevice *device) {
    return create_from_dispatch(&g_icd, physical, info, allocator, device);
}

__attribute__((visibility("default")))
VkResult vkCreateDevice(
    VkPhysicalDevice physicalDevice,
    const VkDeviceCreateInfo *pCreateInfo,
    const void *pAllocator,
    VkDevice *pDevice) {
    PFN_vkCreateDevice next = NULL;
    PFN_vkGetInstanceProcAddr gipa = get_real_gipa();
    pthread_mutex_lock(&g_lock);
    next = g_direct_create;
    VkInstance inst = g_loader.instance;
    pthread_mutex_unlock(&g_lock);
    if (!next) {
        PFN_dlsym rd = get_real_dlsym();
        if (rd) {
            next = (PFN_vkCreateDevice)rd(RTLD_NEXT, "vkCreateDevice");
        }
    }
    return wrapped_create_device_impl(physicalDevice, pCreateInfo, pAllocator, pDevice, next, gipa, inst);
}

static PFN_vkVoidFunction wrap_gipa_common(
    VkInstance instance, const char *pName, PFN_vkGetInstanceProcAddr next_gipa,
    struct create_dispatch *dispatch, PFN_vkCreateDevice wrapper) {
    if (!next_gipa) return NULL;
    PFN_vkVoidFunction fn = next_gipa(instance, pName);
    if (!fn || !pName || !ahb_enabled() || !instance) return fn;
    if (strcmp(pName, "vkCreateDevice") != 0) return fn;
    if (fn == (PFN_vkVoidFunction)vkCreateDevice || fn == (PFN_vkVoidFunction)create_loader ||
        fn == (PFN_vkVoidFunction)create_icd) return fn;

    pthread_mutex_lock(&g_lock);
    *dispatch = (struct create_dispatch){ instance, next_gipa, (PFN_vkCreateDevice)fn };
    pthread_mutex_unlock(&g_lock);
    return (PFN_vkVoidFunction)wrapper;
}

__attribute__((visibility("default")))
PFN_vkVoidFunction vkGetInstanceProcAddr(VkInstance instance, const char *pName) {
    return wrap_gipa_common(instance, pName, get_real_gipa(), &g_loader, create_loader);
}

__attribute__((visibility("default")))
PFN_vkVoidFunction vk_icdGetInstanceProcAddr(VkInstance instance, const char *pName) {
    PFN_vkGetInstanceProcAddr next = NULL;
    pthread_mutex_lock(&g_lock);
    next = g_real_icd_gipa;
    pthread_mutex_unlock(&g_lock);
    if (!next) {
        PFN_dlsym rd = get_real_dlsym();
        if (rd) {
            next = (PFN_vkGetInstanceProcAddr)rd(RTLD_NEXT, "vk_icdGetInstanceProcAddr");
            if (next) {
                pthread_mutex_lock(&g_lock);
                g_real_icd_gipa = next;
                pthread_mutex_unlock(&g_lock);
            }
        }
    }
    return wrap_gipa_common(instance, pName, next, &g_icd, create_icd);
}

STRATOS_NO_SANITIZE
static int str_eq(const char *a, const char *b) {
    while (*a && *a == *b) {
        a++;
        b++;
    }
    return *a == *b;
}

static __thread int g_in_dlsym = 0;

STRATOS_NO_SANITIZE
__attribute__((visibility("default")))
void *dlsym(void *handle, const char *symbol) {
    PFN_dlsym rd = get_real_dlsym();
    if (!rd) {
        return NULL;
    }
    void *res = rd(handle, symbol);
    const uintptr_t sym_addr = (uintptr_t)symbol;
    if (!res || sym_addr == 0 || g_in_dlsym) {
        return res;
    }
#ifdef __ANDROID__
    if (!str_eq(symbol, "vkGetInstanceProcAddr")) return res;
    Dl_info caller;
    if (!dladdr(__builtin_return_address(0), &caller) || !caller.dli_fname ||
        !strstr(caller.dli_fname, "/win32u.so")) return res;
    LOGI("Wrapping win32u Vulkan loader");
#endif
    g_in_dlsym = 1;
    if (str_eq(symbol, "vkGetInstanceProcAddr") && res != (void *)vkGetInstanceProcAddr) {
        __atomic_store_n(&g_real_gipa, (PFN_vkGetInstanceProcAddr)res, __ATOMIC_RELEASE);
        if (ahb_enabled()) {
            res = (void *)vkGetInstanceProcAddr;
        }
    } else if (str_eq(symbol, "vk_icdGetInstanceProcAddr") && res != (void *)vk_icdGetInstanceProcAddr) {
        pthread_mutex_lock(&g_lock);
        g_real_icd_gipa = (PFN_vkGetInstanceProcAddr)res;
        pthread_mutex_unlock(&g_lock);
        if (ahb_enabled()) {
            res = (void *)vk_icdGetInstanceProcAddr;
        }
    } else if (str_eq(symbol, "vkCreateDevice") && res != (void *)vkCreateDevice) {
        pthread_mutex_lock(&g_lock);
        g_direct_create = (PFN_vkCreateDevice)res;
        pthread_mutex_unlock(&g_lock);
        if (ahb_enabled()) {
            res = (void *)vkCreateDevice;
        }
    }
    g_in_dlsym = 0;
    return res;
}

__attribute__((visibility("default")))
int stratos_turnip_get_last_device(
    VkInstance *out_instance,
    VkPhysicalDevice *out_phys,
    VkDevice *out_device,
    PFN_vkGetDeviceProcAddr *out_gdpa) {
    pthread_mutex_lock(&g_lock);
    int ok = (g_last_device != NULL);
    if (ok) {
        if (out_instance) *out_instance = g_last_instance;
        if (out_phys) *out_phys = g_last_phys;
        if (out_device) *out_device = g_last_device;
        if (out_gdpa) *out_gdpa = g_last_gdpa;
    }
    pthread_mutex_unlock(&g_lock);
    return ok;
}

__attribute__((visibility("default")))
uint32_t stratos_turnip_get_last_injected_count(void) {
    pthread_mutex_lock(&g_lock);
    uint32_t n = g_last_injected_count;
    pthread_mutex_unlock(&g_lock);
    return n;
}
