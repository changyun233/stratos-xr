#!/usr/bin/env bash
# End-to-end verification for Track 2A: vkd3d-proton AHB patch, winevulkan patch, and turnip_ahb_enabler.c.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "[1/5] Checking patches..."
git -C external/Proton/wine apply --check "$PWD/patches/wine/winevulkan-android-ahb.patch"
git -C external/Proton/vkd3d-proton apply --check "$PWD/patches/vkd3d-proton/vkd3d-ahb-interop.patch"
bash -n scripts/build-vkd3d-ahb.sh
bash -n scripts/build-turnip-ahb-enabler.sh

echo "[2/5] Checking built NDK Bionic libstratos_turnip_ahb.so..."
NDK_BIN="$PWD/build/android-sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin"
test -f build/turnip-ahb/libstratos_turnip_ahb.so
"$NDK_BIN/llvm-readelf" -h build/turnip-ahb/libstratos_turnip_ahb.so | grep -q 'Class:.*ELF64'
"$NDK_BIN/llvm-readelf" -h build/turnip-ahb/libstratos_turnip_ahb.so | grep -q 'Machine:.*AArch64'
# Android must only intercept the win32u lookup. Exporting Vulkan's own names
# also catches nested AdrenoTools lookups and stalls real device creation.
symbols=$("$NDK_BIN/llvm-nm" -D --defined-only build/turnip-ahb/libstratos_turnip_ahb.so)
for name in stratos_turnip_get_last_device dlsym sxr_loader_gipa; do
    grep -q " $name$" <<<"$symbols"
done
if grep -Eq ' (vkCreateDevice|vkGetInstanceProcAddr|vk_icdGetInstanceProcAddr)$' <<<"$symbols"; then
    echo "Global Vulkan interposition detected" >&2
    exit 1
fi

echo "[3/5] Checking built ARM64EC build/vkd3d-ahb/d3d12core.dll..."
test -f build/vkd3d-ahb/d3d12core.dll
build/fibers/toolchain/bin/llvm-readobj --file-headers build/vkd3d-ahb/d3d12core.dll | grep -q 'IMAGE_FILE_MACHINE_ARM64EC (0xA641)'

echo "[4/5] Running host ASan/UBSan mock-ICD test for turnip_ahb_enabler.c..."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

cat > "$tmp/mock_icd.c" << 'EOF'
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int32_t VkResult;
typedef uint32_t VkFlags;
typedef void *VkInstance;
typedef void *VkPhysicalDevice;
typedef void *VkDevice;
typedef void (*PFN_vkVoidFunction)(void);

typedef struct VkExtensionProperties {
    char extensionName[256];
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

static int g_expose_mem_fd = 1;
static int g_last_ext_count = 0;
static char g_last_exts[16][128];
static const void *g_last_pnext = NULL;

__attribute__((visibility("default")))
void mock_set_expose_mem_fd(int v) { g_expose_mem_fd = v; }

__attribute__((visibility("default")))
int mock_get_last_ext_count(void) { return g_last_ext_count; }

__attribute__((visibility("default")))
const char *mock_get_last_ext(int i) { return (i >= 0 && i < g_last_ext_count) ? g_last_exts[i] : ""; }

__attribute__((visibility("default")))
const void *mock_get_last_pnext(void) { return g_last_pnext; }

static VkResult mock_enum_ext(VkPhysicalDevice pd, const char *layer, uint32_t *count, VkExtensionProperties *props) {
    (void)pd; (void)layer;
    const char *exts[5];
    uint32_t n = 0;
    exts[n++] = "VK_KHR_swapchain";
    exts[n++] = "VK_ANDROID_external_memory_android_hardware_buffer";
    exts[n++] = "VK_EXT_queue_family_foreign";
    exts[n++] = "VK_KHR_external_semaphore_fd";
    if (g_expose_mem_fd) exts[n++] = "VK_KHR_external_memory_fd";
    if (!props) { *count = n; return 0; }
    if (*count < n) n = *count;
    for (uint32_t i = 0; i < n; ++i) {
        memset(&props[i], 0, sizeof(props[i]));
        strncpy(props[i].extensionName, exts[i], 255);
        props[i].specVersion = 1;
    }
    *count = n;
    return 0;
}

static PFN_vkVoidFunction mock_gdpa(VkDevice dev, const char *name) {
    (void)dev; (void)name;
    return (PFN_vkVoidFunction)mock_gdpa;
}

__attribute__((visibility("default")))
VkResult vkCreateDevice(VkPhysicalDevice pd, const VkDeviceCreateInfo *ci, const void *alloc, VkDevice *out) {
    (void)pd; (void)alloc;
    g_last_ext_count = (int)ci->enabledExtensionCount;
    g_last_pnext = ci->pNext;
    for (uint32_t i = 0; i < ci->enabledExtensionCount && i < 16; ++i) {
        strncpy(g_last_exts[i], ci->ppEnabledExtensionNames[i], 127);
        g_last_exts[i][127] = '\0';
    }
    *out = (VkDevice)(uintptr_t)0xCAFEBABEULL;
    return 0;
}

__attribute__((visibility("default")))
PFN_vkVoidFunction vkGetInstanceProcAddr(VkInstance inst, const char *name) {
    (void)inst;
    if (!name) return NULL;
    if (strcmp(name, "vkCreateDevice") == 0) return (PFN_vkVoidFunction)vkCreateDevice;
    if (strcmp(name, "vkEnumerateDeviceExtensionProperties") == 0) return (PFN_vkVoidFunction)mock_enum_ext;
    if (strcmp(name, "vkGetDeviceProcAddr") == 0) return (PFN_vkVoidFunction)mock_gdpa;
    return NULL;
}

__attribute__((visibility("default")))
PFN_vkVoidFunction vk_icdGetInstanceProcAddr(VkInstance inst, const char *name) {
    return vkGetInstanceProcAddr(inst, name);
}
EOF

cat > "$tmp/test_driver.c" << 'EOF'
#define _GNU_SOURCE
#include <assert.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int32_t VkResult;
typedef uint32_t VkFlags;
typedef void *VkInstance;
typedef void *VkPhysicalDevice;
typedef void *VkDevice;
typedef void (*PFN_vkVoidFunction)(void);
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
typedef PFN_vkVoidFunction (*PFN_vkGetInstanceProcAddr)(VkInstance, const char *);
typedef PFN_vkVoidFunction (*PFN_vkGetDeviceProcAddr)(VkDevice, const char *);
typedef VkResult (*PFN_vkCreateDevice)(VkPhysicalDevice, const VkDeviceCreateInfo *, const void *, VkDevice *);

static int has_ext(int (*get_n)(void), const char *(*get_e)(int), const char *name) {
    int n = get_n();
    int hits = 0;
    for (int i = 0; i < n; ++i) {
        if (strcmp(get_e(i), name) == 0) hits++;
    }
    return hits;
}

int main(int argc, char **argv) {
    assert(argc == 3);
    void *icd = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    assert(icd);
    void (*set_expose)(int) = dlsym(icd, "mock_set_expose_mem_fd");
    int (*get_n)(void) = dlsym(icd, "mock_get_last_ext_count");
    const char *(*get_e)(int) = dlsym(icd, "mock_get_last_ext");
    const void *(*get_pnext)(void) = dlsym(icd, "mock_get_last_pnext");
    int (*get_last)(VkInstance *, VkPhysicalDevice *, VkDevice *, PFN_vkGetDeviceProcAddr *) =
        dlsym(RTLD_DEFAULT, "stratos_turnip_get_last_device");
    uint32_t (*get_inj)(void) = dlsym(RTLD_DEFAULT, "stratos_turnip_get_last_injected_count");
    assert(set_expose && get_n && get_e && get_pnext && get_last && get_inj);

    const char *mode = argv[2];
    VkInstance inst = (VkInstance)(uintptr_t)0x1111ULL;
    VkPhysicalDevice phys = (VkPhysicalDevice)(uintptr_t)0x2222ULL;
    VkDevice dev = NULL;
    int sentinel_pnext = 42;
    const char *orig_exts[] = { "VK_KHR_swapchain", "VK_EXT_queue_family_foreign" };
    VkDeviceCreateInfo ci = {
        .sType = 3,
        .pNext = &sentinel_pnext,
        .enabledExtensionCount = 2,
        .ppEnabledExtensionNames = orig_exts,
    };

    PFN_vkGetInstanceProcAddr gipa = (PFN_vkGetInstanceProcAddr)dlsym(icd, "vkGetInstanceProcAddr");
    assert(gipa);
    PFN_vkCreateDevice create_dev = (PFN_vkCreateDevice)gipa(inst, "vkCreateDevice");
    assert(create_dev);

    if (strcmp(mode, "off") == 0) {
        assert(create_dev(phys, &ci, NULL, &dev) == 0);
        assert(get_n() == 2);
        assert(get_pnext() == &sentinel_pnext);
        assert(get_last(NULL, NULL, NULL, NULL) == 0);
        printf("PASS mode=off\n");
    } else if (strcmp(mode, "on") == 0) {
        set_expose(1);
        assert(create_dev(phys, &ci, NULL, &dev) == 0);
        assert(dev == (VkDevice)(uintptr_t)0xCAFEBABEULL);
        assert(get_pnext() == &sentinel_pnext);
        // 2 original + 3 injected (foreign already present -> deduplicated!)
        assert(get_n() == 5);
        assert(get_inj() == 3);
        assert(has_ext(get_n, get_e, "VK_KHR_swapchain") == 1);
        assert(has_ext(get_n, get_e, "VK_EXT_queue_family_foreign") == 1);
        assert(has_ext(get_n, get_e, "VK_ANDROID_external_memory_android_hardware_buffer") == 1);
        assert(has_ext(get_n, get_e, "VK_KHR_external_semaphore_fd") == 1);
        assert(has_ext(get_n, get_e, "VK_KHR_external_memory_fd") == 1);

        VkInstance out_i = NULL; VkPhysicalDevice out_p = NULL; VkDevice out_d = NULL; PFN_vkGetDeviceProcAddr out_gdpa = NULL;
        assert(get_last(&out_i, &out_p, &out_d, &out_gdpa) == 1);
        assert(out_i == inst && out_p == phys && out_d == dev && out_gdpa != NULL);

        // Also test missing VK_KHR_external_memory_fd is skipped cleanly, and vk_icdGetInstanceProcAddr works
        set_expose(0);
        PFN_vkGetInstanceProcAddr icd_gipa = (PFN_vkGetInstanceProcAddr)dlsym(icd, "vk_icdGetInstanceProcAddr");
        PFN_vkCreateDevice create_dev2 = (PFN_vkCreateDevice)icd_gipa(inst, "vkCreateDevice");
        assert(create_dev2(phys, &ci, NULL, &dev) == 0);
        assert(get_n() == 4);
        assert(get_inj() == 2);
        assert(has_ext(get_n, get_e, "VK_KHR_external_memory_fd") == 0);
        printf("PASS mode=on\n");
    }
    return 0;
}
EOF

gcc -O2 -fPIC -shared -Wl,-Bsymbolic -Wall -Wextra -Werror "$tmp/mock_icd.c" -o "$tmp/libmock_icd.so"

# (A) Real LD_PRELOAD interception test (dlsym + vkGetInstanceProcAddr + vk_icdGetInstanceProcAddr + vkCreateDevice)
gcc -O2 -fPIC -shared -Wall -Wextra -Werror tools/android/turnip_ahb_enabler.c -ldl -lpthread -o "$tmp/libstratos_turnip_ahb_host.so"
gcc -O2 -Wall -Wextra -Werror "$tmp/test_driver.c" -ldl -o "$tmp/test_driver"
LD_PRELOAD="$tmp/libstratos_turnip_ahb_host.so" STRATOS_XR_AHB=0 "$tmp/test_driver" "$tmp/libmock_icd.so" off
LD_PRELOAD="$tmp/libstratos_turnip_ahb_host.so" STRATOS_XR_AHB=1 "$tmp/test_driver" "$tmp/libmock_icd.so" on

# (B) Direct ASan + UBSan memory/UB safety test on turnip_ahb_enabler.c + mock ICD
# Rename exported dlsym only for the ASan binary so libasan's own preinit dlsym isn't intercepted before ASan initializes.
gcc -O2 -fPIC -shared -Wall -Wextra -Werror -fsanitize=address,undefined -Ddlsym=stratos_dlsym_under_test \
    tools/android/turnip_ahb_enabler.c -ldl -lpthread -o "$tmp/libstratos_turnip_ahb_asan.so"
cat > "$tmp/asan_check.c" << 'EOF'
#define _GNU_SOURCE
#include <assert.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int32_t VkResult;
typedef uint32_t VkFlags;
typedef void *VkInstance;
typedef void *VkPhysicalDevice;
typedef void *VkDevice;
typedef void (*PFN_vkVoidFunction)(void);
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
typedef PFN_vkVoidFunction (*PFN_vkGetInstanceProcAddr)(VkInstance, const char *);
typedef PFN_vkVoidFunction (*PFN_vkGetDeviceProcAddr)(VkDevice, const char *);
typedef VkResult (*PFN_vkCreateDevice)(VkPhysicalDevice, const VkDeviceCreateInfo *, const void *, VkDevice *);

extern PFN_vkVoidFunction vkGetInstanceProcAddr(VkInstance, const char *);
extern int stratos_turnip_get_last_device(VkInstance *, VkPhysicalDevice *, VkDevice *, PFN_vkGetDeviceProcAddr *);
extern uint32_t stratos_turnip_get_last_injected_count(void);

int main(int argc, char **argv) {
    assert(argc == 2);
    void *icd = dlopen(argv[1], RTLD_NOW | RTLD_GLOBAL);
    assert(icd);
    assert(setenv("STRATOS_XR_AHB", "1", 1) == 0);
    VkInstance inst = (VkInstance)(uintptr_t)0x3333ULL;
    VkPhysicalDevice phys = (VkPhysicalDevice)(uintptr_t)0x4444ULL;
    VkDevice dev = NULL;
    const char *orig_exts[] = { "VK_KHR_swapchain" };
    VkDeviceCreateInfo ci = {
        .sType = 3,
        .enabledExtensionCount = 1,
        .ppEnabledExtensionNames = orig_exts,
    };
    PFN_vkCreateDevice cd = (PFN_vkCreateDevice)vkGetInstanceProcAddr(inst, "vkCreateDevice");
    assert(cd);
    assert(cd(phys, &ci, NULL, &dev) == 0);
    assert(stratos_turnip_get_last_injected_count() == 4);
    VkDevice out_d = NULL;
    assert(stratos_turnip_get_last_device(NULL, NULL, &out_d, NULL) == 1 && out_d == dev);
    printf("PASS asan+ubsan\n");
    return 0;
}
EOF
gcc -O2 -Wall -Wextra -Werror -fsanitize=address,undefined "$tmp/asan_check.c" \
    "$tmp/libstratos_turnip_ahb_asan.so" -Wl,-rpath,"$tmp" -ldl -o "$tmp/asan_check"
"$tmp/asan_check" "$tmp/libmock_icd.so"

echo "[5/5] ALL TRACK 2A CHECKS PASSED"
