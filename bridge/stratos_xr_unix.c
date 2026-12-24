/*
 * stratos_xr_unix.c — StratosXR Zero-Copy OpenXR Runtime (Bionic Unixlib Half: stratos_xr.so)
 *
 * Manages:
 *   1. AF_UNIX SOCK_SEQPACKET connection to @winlatorxr.direct (WXR_DIRECT_V3)
 *   2. Read-only mmap of stratos_xr_gaze_shm received via WXR_DIRECT_V3_WELCOME
 *   3. Real Turnip VkDevice handle unwrapping (winevulkan client->unix->host)
 *      with dispatch resolved against the same native loader as win32u
 *   4. Real AHardwareBuffer allocation, Turnip VkImage + VkDeviceMemory import,
 *      and AHardwareBuffer_sendHandleToUnixSocket()
 *   5. Non-blocking async 2-ring VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_SYNC_FD_BIT
 *      pipeline (WXR_DIRECT_V3_FRAME + RELEASE)
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <time.h>

#ifndef STRATOS_XR_HOST_TEST
#include <dlfcn.h>
#include <android/hardware_buffer.h>
#include <android/log.h>
#define VK_NO_PROTOTYPES
#define VK_USE_PLATFORM_ANDROID_KHR
#include <vulkan/vulkan.h>
#define WIN32_NO_STATUS
#include "windef.h"
#include "winbase.h"
#include "winternl.h"
#undef WIN32_NO_STATUS
#include "ntstatus.h"
#include "wine/unixlib.h"
#define SXR_LOGI(...) __android_log_print(ANDROID_LOG_INFO, "StratosXR", __VA_ARGS__)
#define SXR_LOGE(...) __android_log_print(ANDROID_LOG_ERROR, "StratosXR", __VA_ARGS__)
#define SXR_LOADER_MAGIC 0x01CDC0DEULL
#else
#include <stdint.h>
typedef int32_t NTSTATUS;
#define STATUS_SUCCESS 0
#define STATUS_INVALID_PARAMETER ((NTSTATUS)0xC000000D)
#define STATUS_UNSUCCESSFUL      ((NTSTATUS)0xC0000001)
#endif

#include "stratos_xr_bridge.h"

struct sxr_slot {
    int used;
    uint32_t width, height, array_size, ahb_format, is_depth;
    uint64_t vk_images[2];
#ifndef STRATOS_XR_HOST_TEST
    AHardwareBuffer *ahb[2];
    VkImage img[2];
    VkDeviceMemory mem[2];
#endif
};

#ifndef STRATOS_XR_HOST_TEST
struct sxr_vk_procs {
    PFN_vkGetDeviceProcAddr                      pvkGetDeviceProcAddr;
    PFN_vkGetAndroidHardwareBufferPropertiesANDROID pvkGetAHBProps;
    PFN_vkCreateImage                            pvkCreateImage;
    PFN_vkDestroyImage                           pvkDestroyImage;
    PFN_vkAllocateMemory                         pvkAllocateMemory;
    PFN_vkFreeMemory                             pvkFreeMemory;
    PFN_vkBindImageMemory                        pvkBindImageMemory;
    PFN_vkQueueSubmit                            pvkQueueSubmit;
    PFN_vkCreateSemaphore                        pvkCreateSemaphore;
    PFN_vkDestroySemaphore                       pvkDestroySemaphore;
    PFN_vkGetSemaphoreFdKHR                      pvkGetSemaphoreFdKHR;

};
#endif

static struct {
    int sock;
    int gaze_fd;
    uint32_t ring_size;
    const struct stratos_xr_gaze_shm *gaze_shm;
    uint64_t vk_instance;
    uint64_t vk_physical_device;
    uint64_t vk_device;
    uint64_t vk_queue;
    uint32_t vk_queue_family;
    uint64_t pending_frame[WXR_DIRECT_V3_MAX_RING_SIZE];
    int release_sync_fd[WXR_DIRECT_V3_MAX_RING_SIZE];
    struct sxr_slot slots[STRATOS_XR_MAX_SLOTS];
    uint32_t next_slot;
#ifndef STRATOS_XR_HOST_TEST
    struct sxr_vk_procs vk;
    VkSemaphore sem[WXR_DIRECT_V3_MAX_RING_SIZE];
    int vk_ready;
#endif
} g = {
    .sock = -1,
    .gaze_fd = -1,
    .ring_size = WXR_DIRECT_V3_RING_SIZE,
    .release_sync_fd = { -1, -1, -1 },
};

static int send_msg_fds(int sock, const void *msg, size_t len, const int *fds, size_t fd_count) {
    struct iovec iov = { .iov_base = (void *)msg, .iov_len = len };
    struct msghdr mh;
    memset(&mh, 0, sizeof(mh));
    mh.msg_iov = &iov;
    mh.msg_iovlen = 1;

    char cbuf[CMSG_SPACE(sizeof(int) * WXR_DIRECT_V3_MAX_FDS)];
    if (fd_count > 0) {
        if (fd_count > WXR_DIRECT_V3_MAX_FDS) return -1;
        memset(cbuf, 0, sizeof(cbuf));
        mh.msg_control = cbuf;
        mh.msg_controllen = CMSG_SPACE(sizeof(int) * fd_count);
        struct cmsghdr *cm = CMSG_FIRSTHDR(&mh);
        cm->cmsg_level = SOL_SOCKET;
        cm->cmsg_type = SCM_RIGHTS;
        cm->cmsg_len = CMSG_LEN(sizeof(int) * fd_count);
        memcpy(CMSG_DATA(cm), fds, sizeof(int) * fd_count);
    }
    return sendmsg(sock, &mh, MSG_NOSIGNAL) == (ssize_t)len ? 0 : -1;
}

static ssize_t recv_msg_fds(int sock, void *buf, size_t cap, int *fds, size_t max_fds, size_t *out_fds, int flags) {
    struct iovec iov = { .iov_base = buf, .iov_len = cap };
    struct msghdr mh;
    memset(&mh, 0, sizeof(mh));
    mh.msg_iov = &iov;
    mh.msg_iovlen = 1;
    char cbuf[CMSG_SPACE(sizeof(int) * WXR_DIRECT_V3_MAX_FDS)];
    mh.msg_control = cbuf;
    mh.msg_controllen = sizeof(cbuf);

    ssize_t n = recvmsg(sock, &mh, flags | MSG_CMSG_CLOEXEC);
    if (out_fds) *out_fds = 0;
    if (n < 0) return n;

    size_t got = 0;
    for (struct cmsghdr *cm = CMSG_FIRSTHDR(&mh); cm; cm = CMSG_NXTHDR(&mh, cm)) {
        if (cm->cmsg_level == SOL_SOCKET && cm->cmsg_type == SCM_RIGHTS) {
            size_t cnt = (cm->cmsg_len - CMSG_LEN(0)) / sizeof(int);
            const int *arr = (const int *)CMSG_DATA(cm);
            for (size_t i = 0; i < cnt; i++) {
                if (fds && got < max_fds) fds[got++] = arr[i];
                else close(arr[i]);
            }
        }
    }
    if (!n || (mh.msg_flags & (MSG_TRUNC | MSG_CTRUNC))) {
        while (got) close(fds[--got]);
        errno = EPROTO;
        return -1;
    }
    if (out_fds) *out_fds = got;
    return n;
}

/* Keep the other ring's fence when releases arrive out of order. */
static int receive_release(void) {
    struct wxr_v3_release rel;
    int fds[2];
    size_t count;
    ssize_t n = recv_msg_fds(g.sock, &rel, sizeof(rel), fds, 2, &count, MSG_DONTWAIT);
    if (n < 0) return errno == EINTR || errno == EAGAIN ? 0 : -1;
    if (n != sizeof(rel) || rel.hdr.type != WXR_DIRECT_V3_RELEASE ||
        rel.hdr.version != WXR_DIRECT_V3_VERSION ||
        rel.hdr.payload_size != sizeof(rel) - sizeof(rel.hdr) ||
        rel.ring_index >= g.ring_size || !rel.frame_id ||
        rel.frame_id != g.pending_frame[rel.ring_index] || rel.status ||
        count > 1 || rel.has_sync_fd != count) {
        while (count) close(fds[--count]);
        return -1;
    }
    g.pending_frame[rel.ring_index] = 0;
    if (count) g.release_sync_fd[rel.ring_index] = fds[0];
    return 1;
}

#ifndef STRATOS_XR_HOST_TEST
/* Unwrap a PE winevulkan dispatchable handle (struct vulkan_client_object ->
 * unix_handle -> struct vulkan_object.host_handle) if loader_magic matches. */
static uint64_t unwrap_wine_vk_handle(uint64_t client_handle) {
    if (!client_handle) return 0;
    const uint64_t *client = (const uint64_t *)(uintptr_t)client_handle;
    if (client[0] != SXR_LOADER_MAGIC || !client[1]) return 0;
    const uint64_t *unix_obj = (const uint64_t *)(uintptr_t)client[1];
    /* Both halves of vulkan_object_init_ptr must agree on the mapping.
     * A PE dispatchable handle must never reach a native Vulkan call. */
    return unix_obj[1] == client_handle ? unix_obj[0] : 0;
}

static uint32_t find_mem_type(uint32_t type_bits) {
    for (uint32_t i = 0; i < 32; i++) {
        if (type_bits & (1u << i)) return i;
    }
    return 0;
}

static void cleanup_vk_sync(void) {
    if (!g.vk_device || !g.vk.pvkDestroySemaphore) return;
    VkDevice dev = (VkDevice)(uintptr_t)g.vk_device;
    for (uint32_t r = 0; r < WXR_DIRECT_V3_MAX_RING_SIZE; r++) {
        if (g.sem[r] != VK_NULL_HANDLE) {
            g.vk.pvkDestroySemaphore(dev, g.sem[r], NULL);
            g.sem[r] = VK_NULL_HANDLE;
        }
    }
    g.vk_ready = 0;
}

static int init_vk_procs_and_sync(PFN_vkGetDeviceProcAddr gdpa) {
    if (!g.vk_device || !g.vk_queue || !gdpa) return 0;
    VkDevice dev = (VkDevice)(uintptr_t)g.vk_device;
    memset(&g.vk, 0, sizeof(g.vk));
    g.vk.pvkGetDeviceProcAddr = gdpa;
#define LOAD(field, name) g.vk.field = (__typeof__(g.vk.field))gdpa(dev, name)
    LOAD(pvkGetAHBProps, "vkGetAndroidHardwareBufferPropertiesANDROID");
    LOAD(pvkCreateImage, "vkCreateImage");
    LOAD(pvkDestroyImage, "vkDestroyImage");
    LOAD(pvkAllocateMemory, "vkAllocateMemory");
    LOAD(pvkFreeMemory, "vkFreeMemory");
    LOAD(pvkBindImageMemory, "vkBindImageMemory");
    LOAD(pvkQueueSubmit, "vkQueueSubmit");
    LOAD(pvkCreateSemaphore, "vkCreateSemaphore");
    LOAD(pvkDestroySemaphore, "vkDestroySemaphore");
    LOAD(pvkGetSemaphoreFdKHR, "vkGetSemaphoreFdKHR");

#undef LOAD

    if (!g.vk.pvkGetAHBProps || !g.vk.pvkCreateImage || !g.vk.pvkAllocateMemory ||
        !g.vk.pvkDestroyImage || !g.vk.pvkFreeMemory ||
        !g.vk.pvkBindImageMemory || !g.vk.pvkDestroySemaphore ||
        !g.vk.pvkQueueSubmit ||
        !g.vk.pvkCreateSemaphore || !g.vk.pvkGetSemaphoreFdKHR) {
        SXR_LOGE("Missing Turnip device functions: AHB=%d SYNC_FD=%d",
                 !!g.vk.pvkGetAHBProps, !!g.vk.pvkGetSemaphoreFdKHR);
        return 0;
    }

    cleanup_vk_sync();
    for (uint32_t r = 0; r < WXR_DIRECT_V3_MAX_RING_SIZE; r++) {
        VkExportSemaphoreCreateInfo esci = {
            .sType = VK_STRUCTURE_TYPE_EXPORT_SEMAPHORE_CREATE_INFO,
            .handleTypes = VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_SYNC_FD_BIT,
        };
        VkSemaphoreCreateInfo sci = {
            .sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO,
            .pNext = &esci,
        };
        if (g.vk.pvkCreateSemaphore(dev, &sci, NULL, &g.sem[r]) != VK_SUCCESS) {
            cleanup_vk_sync();
            SXR_LOGE("vkCreateSemaphore(SYNC_FD) failed");
            return 0;
        }
    }
    g.vk_ready = 1;
    SXR_LOGI("Turnip VkDevice bound: dev=%#llx queue=%#llx family=%u",
             (unsigned long long)g.vk_device, (unsigned long long)g.vk_queue, g.vk_queue_family);
    return 1;
}

static void destroy_slot_resources(struct sxr_slot *s) {
    VkDevice dev = (VkDevice)(uintptr_t)g.vk_device;
    for (int l = 0; l < 2; l++) {
        if (dev && s->img[l] != VK_NULL_HANDLE && g.vk.pvkDestroyImage) {
            g.vk.pvkDestroyImage(dev, s->img[l], NULL);
            s->img[l] = VK_NULL_HANDLE;
        }
        if (dev && s->mem[l] != VK_NULL_HANDLE && g.vk.pvkFreeMemory) {
            g.vk.pvkFreeMemory(dev, s->mem[l], NULL);
            s->mem[l] = VK_NULL_HANDLE;
        }
        if (s->ahb[l]) {
            AHardwareBuffer_release(s->ahb[l]);
            s->ahb[l] = NULL;
        }
        s->vk_images[l] = 0;
    }
    s->used = 0;
}

static uint32_t ahb_format_to_native(uint32_t ahb_fmt, uint32_t is_depth) {
    if (!is_depth) return AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM;
    switch (ahb_fmt) {
    case WXR_AHB_FMT_D32_FLOAT_S8_UINT: return AHARDWAREBUFFER_FORMAT_D32_FLOAT_S8_UINT;
    case WXR_AHB_FMT_D24_UNORM_S8_UINT: return AHARDWAREBUFFER_FORMAT_D24_UNORM_S8_UINT;
    case WXR_AHB_FMT_D16_UNORM:         return AHARDWAREBUFFER_FORMAT_D16_UNORM;
    case WXR_AHB_FMT_D32_FLOAT:
    default:                            return AHARDWAREBUFFER_FORMAT_D32_FLOAT;
    }
}

static VkFormat native_ahb_to_vk_format(uint32_t native_fmt, uint32_t is_depth) {
    if (!is_depth) return VK_FORMAT_R8G8B8A8_UNORM;
    switch (native_fmt) {
    case AHARDWAREBUFFER_FORMAT_D32_FLOAT_S8_UINT: return VK_FORMAT_D32_SFLOAT_S8_UINT;
    case AHARDWAREBUFFER_FORMAT_D24_UNORM_S8_UINT: return VK_FORMAT_D24_UNORM_S8_UINT;
    case AHARDWAREBUFFER_FORMAT_D16_UNORM:         return VK_FORMAT_D16_UNORM;
    case AHARDWAREBUFFER_FORMAT_D32_FLOAT:
    default:                                       return VK_FORMAT_D32_SFLOAT;
    }
}

static int import_ahb_to_vk(AHardwareBuffer *ahb, uint32_t width, uint32_t height,
                            uint32_t is_depth, uint32_t native_fmt,
                            VkImage *out_img, VkDeviceMemory *out_mem) {
    VkDevice dev = (VkDevice)(uintptr_t)g.vk_device;
    VkAndroidHardwareBufferFormatPropertiesANDROID fmt_props = {
        .sType = VK_STRUCTURE_TYPE_ANDROID_HARDWARE_BUFFER_FORMAT_PROPERTIES_ANDROID,
    };
    VkAndroidHardwareBufferPropertiesANDROID ahb_props = {
        .sType = VK_STRUCTURE_TYPE_ANDROID_HARDWARE_BUFFER_PROPERTIES_ANDROID,
        .pNext = &fmt_props,
    };
    VkResult vr = g.vk.pvkGetAHBProps(dev, ahb, &ahb_props);
    if (vr != VK_SUCCESS) {
        SXR_LOGE("vkGetAndroidHardwareBufferPropertiesANDROID failed: %d", vr);
        return -1;
    }

    VkFormat expected = native_ahb_to_vk_format(native_fmt, is_depth);
    if (fmt_props.format != expected || !ahb_props.memoryTypeBits || !ahb_props.allocationSize) {
        SXR_LOGE("Invalid AHB import: format=%d expected=%d memoryTypes=%#x size=%llu",
                 fmt_props.format, expected, ahb_props.memoryTypeBits,
                 (unsigned long long)ahb_props.allocationSize);
        return -1;
    }
    /* Turnip needs the mutable view formats to select a compatible layout
     * for the UNORM allocation and sRGB render target. */
    const VkFormat formats[] = { VK_FORMAT_R8G8B8A8_UNORM, VK_FORMAT_R8G8B8A8_SRGB };
    VkImageFormatListCreateInfo list = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_FORMAT_LIST_CREATE_INFO,
        .viewFormatCount = 2,
        .pViewFormats = formats,
    };
    VkExternalMemoryImageCreateInfo emici = {
        .pNext = is_depth ? NULL : &list,
        .sType = VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_IMAGE_CREATE_INFO,
        .handleTypes = VK_EXTERNAL_MEMORY_HANDLE_TYPE_ANDROID_HARDWARE_BUFFER_BIT_ANDROID,
    };
    VkImageCreateInfo ici = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,
        .pNext = &emici,
        .flags = is_depth ? 0 : VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT,
        .imageType = VK_IMAGE_TYPE_2D,
        .format = fmt_props.format,
        .extent = { width, height, 1 },
        .mipLevels = 1,
        .arrayLayers = 1,
        .samples = VK_SAMPLE_COUNT_1_BIT,
        .tiling = VK_IMAGE_TILING_OPTIMAL,
        .usage = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT |
                 VK_IMAGE_USAGE_TRANSFER_DST_BIT |
                 (is_depth ? VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT
                           : VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT),
        .sharingMode = VK_SHARING_MODE_EXCLUSIVE,
        .initialLayout = VK_IMAGE_LAYOUT_UNDEFINED,
    };
    VkImage img = VK_NULL_HANDLE;
    vr = g.vk.pvkCreateImage(dev, &ici, NULL, &img);
    if (vr != VK_SUCCESS) {
        SXR_LOGE("vkCreateImage(AHB %ux%u depth=%u fmt=%d) failed: %d",
                 width, height, is_depth, ici.format, vr);
        return -1;
    }

    VkImportAndroidHardwareBufferInfoANDROID imp = {
        .sType = VK_STRUCTURE_TYPE_IMPORT_ANDROID_HARDWARE_BUFFER_INFO_ANDROID,
        .buffer = ahb,
    };
    VkMemoryDedicatedAllocateInfo ded = {
        .sType = VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO,
        .pNext = &imp,
        .image = img,
    };
    VkMemoryAllocateInfo mai = {
        .sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
        .pNext = &ded,
        .allocationSize = ahb_props.allocationSize,
        .memoryTypeIndex = find_mem_type(ahb_props.memoryTypeBits),
    };
    VkDeviceMemory mem = VK_NULL_HANDLE;
    vr = g.vk.pvkAllocateMemory(dev, &mai, NULL, &mem);
    if (vr != VK_SUCCESS) {
        SXR_LOGE("vkAllocateMemory(AHB import) failed: %d", vr);
        g.vk.pvkDestroyImage(dev, img, NULL);
        return -1;
    }
    vr = g.vk.pvkBindImageMemory(dev, img, mem, 0);
    if (vr != VK_SUCCESS) {
        SXR_LOGE("vkBindImageMemory(AHB) failed: %d", vr);
        g.vk.pvkFreeMemory(dev, mem, NULL);
        g.vk.pvkDestroyImage(dev, img, NULL);
        return -1;
    }
    *out_img = img;
    *out_mem = mem;
    return 0;
}

static uint32_t probe_depth_ahb_caps(void) {
    static const struct { uint32_t native_fmt; uint32_t cap; } kProbes[] = {
        { AHARDWAREBUFFER_FORMAT_D32_FLOAT_S8_UINT, SXR_DEPTH_CAP_D32F_S8 },
        { AHARDWAREBUFFER_FORMAT_D32_FLOAT,         SXR_DEPTH_CAP_D32F    },
        { AHARDWAREBUFFER_FORMAT_D24_UNORM_S8_UINT, SXR_DEPTH_CAP_D24_S8  },
        { AHARDWAREBUFFER_FORMAT_D16_UNORM,         SXR_DEPTH_CAP_D16     },
    };
    VkDevice dev = (VkDevice)(uintptr_t)g.vk_device;
    uint64_t usage = (1ULL << 8) /* GPU_SAMPLED_IMAGE */ | (1ULL << 9) /* GPU_FRAMEBUFFER */;
    uint32_t mask = 0u;
    for (size_t i = 0; i < sizeof(kProbes) / sizeof(kProbes[0]); i++) {
        AHardwareBuffer_Desc desc;
        memset(&desc, 0, sizeof(desc));
        desc.width = 16u;
        desc.height = 16u;
        desc.layers = 1u;
        desc.format = kProbes[i].native_fmt;
        desc.usage = usage;
        AHardwareBuffer *ahb = NULL;
        if (AHardwareBuffer_allocate(&desc, &ahb) != 0 || !ahb) continue;
        VkImage img = VK_NULL_HANDLE;
        VkDeviceMemory mem = VK_NULL_HANDLE;
        if (import_ahb_to_vk(ahb, 16u, 16u, 1u, kProbes[i].native_fmt, &img, &mem) == 0) {
            mask |= kProbes[i].cap;
            g.vk.pvkDestroyImage(dev, img, NULL);
            g.vk.pvkFreeMemory(dev, mem, NULL);
        }
        AHardwareBuffer_release(ahb);
    }
    SXR_LOGI("Probed Gralloc+Turnip depth AHB caps=0x%x (D32FS8=%u D32F=%u D24S8=%u D16=%u)",
             mask >> 16, !!(mask & SXR_DEPTH_CAP_D32F_S8), !!(mask & SXR_DEPTH_CAP_D32F),
             !!(mask & SXR_DEPTH_CAP_D24_S8), !!(mask & SXR_DEPTH_CAP_D16));
    return mask;
}

static int export_acquire_sync_fd(uint32_t ring_index, int *fd) {
    if (!g.vk_ready || !g.vk_queue) return -1;
    uint32_t r = ring_index % g.ring_size;
    VkDevice dev = (VkDevice)(uintptr_t)g.vk_device;
    VkQueue queue = (VkQueue)(uintptr_t)g.vk_queue;
    VkSemaphore sem = g.sem[r];

    /* A signal-only submit orders all preceding work on the locked D3D12 queue. */
    VkSubmitInfo si = {
        .sType = VK_STRUCTURE_TYPE_SUBMIT_INFO,
        .signalSemaphoreCount = 1,
        .pSignalSemaphores = &sem,
    };
    VkResult result = g.vk.pvkQueueSubmit(queue, 1, &si, VK_NULL_HANDLE);
    if (result != VK_SUCCESS) {
        SXR_LOGE("vkQueueSubmit(sync) failed: %d", result);
        return -1;
    }

    VkSemaphoreGetFdInfoKHR sgi = {
        .sType = VK_STRUCTURE_TYPE_SEMAPHORE_GET_FD_INFO_KHR,
        .semaphore = sem,
        .handleType = VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_SYNC_FD_BIT,
    };
    result = g.vk.pvkGetSemaphoreFdKHR(dev, &sgi, fd);
    if (result != VK_SUCCESS) SXR_LOGE("vkGetSemaphoreFdKHR(sync) failed: %d", result);
    return result == VK_SUCCESS ? 0 : -1;
}
#endif

static NTSTATUS op_connect(void *args) {
    struct sxr_connect_params *p = (struct sxr_connect_params *)args;
    if (!p || p->abi_version != STRATOS_XR_BRIDGE_ABI) return STATUS_INVALID_PARAMETER;
    if (g.sock >= 0) close(g.sock);

    int sock = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
    if (sock < 0) return STATUS_UNSUCCESSFUL;

    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    socklen_t alen;
    if (p->socket_name[0] != '\0') {
        size_t nlen = strnlen(p->socket_name, sizeof(addr.sun_path) - 1);
        memcpy(addr.sun_path, p->socket_name, nlen);
        addr.sun_path[nlen] = '\0';
        alen = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + nlen + 1);
    } else {
        addr.sun_path[0] = '\0';
        size_t slen = strlen(WXR_DIRECT_V3_SOCKET);
        memcpy(addr.sun_path + 1, WXR_DIRECT_V3_SOCKET, slen);
        alen = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + slen);
    }

#ifdef STRATOS_XR_HOST_TEST
    if (addr.sun_path[0] == '@') {
        addr.sun_path[0] = 0;
        alen--;
    }
#endif
    if (connect(sock, (struct sockaddr *)&addr, alen) != 0) {
#ifndef STRATOS_XR_HOST_TEST
        SXR_LOGE("Direct socket connect failed: %s", strerror(errno));
#endif
        close(sock);
        return STATUS_UNSUCCESSFUL;
    }

    struct wxr_v3_hello hi;
    memset(&hi, 0, sizeof(hi));
    hi.hdr.type = WXR_DIRECT_V3_HELLO;
    hi.hdr.version = WXR_DIRECT_V3_VERSION;
    hi.hdr.payload_size = (uint32_t)(sizeof(hi) - sizeof(hi.hdr));
    hi.pid = p->pid ? p->pid : (uint32_t)getpid();
    hi.flags = p->flags;
    hi.preferred_sr_mode = p->preferred_sr_mode;
    hi.preferred_interp_mode = p->preferred_interp_mode;

    if (send_msg_fds(sock, &hi, sizeof(hi), NULL, 0) != 0) {
        close(sock);
        return STATUS_UNSUCCESSFUL;
    }

    struct wxr_v3_welcome wc;
    int fds[4];
    size_t nfds = 0;
    ssize_t n = recv_msg_fds(sock, &wc, sizeof(wc), fds, 4, &nfds, 0);
    if (n != (ssize_t)sizeof(wc) || wc.hdr.type != WXR_DIRECT_V3_WELCOME ||
        wc.hdr.version != WXR_DIRECT_V3_VERSION) {
        for (size_t i = 0; i < nfds; i++) close(fds[i]);
        close(sock);
        return STATUS_UNSUCCESSFUL;
    }

#ifndef STRATOS_XR_HOST_TEST
    SXR_LOGI("Connected to Direct v%u gaze=%u", wc.hdr.version, wc.has_gaze_shm);
#endif
    g.sock = sock;
    g.ring_size = (p->flags & WXR_HELLO_FLAG_TRIPLE_RING)
                      ? WXR_DIRECT_V3_MAX_RING_SIZE
                      : WXR_DIRECT_V3_RING_SIZE;
    p->out_display_width = wc.display_width;
    p->out_display_height = wc.display_height;
    p->out_has_gaze_shm = 0u;
    if (nfds > 0) {
        void *m = mmap(NULL, sizeof(struct stratos_xr_gaze_shm), PROT_READ, MAP_SHARED, fds[0], 0);
        if (m != MAP_FAILED) {
            g.gaze_fd = fds[0];
            g.gaze_shm = (const struct stratos_xr_gaze_shm *)m;
            p->out_has_gaze_shm = 1u;
        } else {
            close(fds[0]);
        }
        for (size_t i = 1; i < nfds; i++) close(fds[i]);
    }
    return STATUS_SUCCESS;
}

static NTSTATUS op_disconnect(void *args) {
    (void)args;
#ifndef STRATOS_XR_HOST_TEST
    for (uint32_t i = 0; i < STRATOS_XR_MAX_SLOTS; i++) {
        if (g.slots[i].used) destroy_slot_resources(&g.slots[i]);
    }
    cleanup_vk_sync();
#endif
    if (g.gaze_shm) {
        munmap((void *)g.gaze_shm, sizeof(struct stratos_xr_gaze_shm));
        g.gaze_shm = NULL;
    }
    if (g.gaze_fd >= 0) { close(g.gaze_fd); g.gaze_fd = -1; }
    for (int i = 0; i < (int)WXR_DIRECT_V3_MAX_RING_SIZE; i++) {
        g.pending_frame[i] = 0;
        if (g.release_sync_fd[i] >= 0) { close(g.release_sync_fd[i]); g.release_sync_fd[i] = -1; }
    }
    if (g.sock >= 0) { close(g.sock); g.sock = -1; }
    g.ring_size = WXR_DIRECT_V3_RING_SIZE;
    g.next_slot = 0;
    return STATUS_SUCCESS;
}

static NTSTATUS op_bind_device(void *args) {
    struct sxr_bind_device_params *p = (struct sxr_bind_device_params *)args;
    if (!p) return STATUS_INVALID_PARAMETER;

    g.vk_instance = p->vk_instance;
    g.vk_physical_device = p->vk_physical_device;
    g.vk_device = p->vk_device;
    g.vk_queue = p->vk_queue;
    g.vk_queue_family = p->vk_queue_family;

#ifndef STRATOS_XR_HOST_TEST
    g.vk_instance = unwrap_wine_vk_handle(p->vk_instance);
    g.vk_physical_device = unwrap_wine_vk_handle(p->vk_physical_device);
    g.vk_device = unwrap_wine_vk_handle(p->vk_device);
    g.vk_queue = unwrap_wine_vk_handle(p->vk_queue);

    if (!g.vk_device || !g.vk_queue) {
        SXR_LOGE("Invalid Wine D3D12 Vulkan device/queue: device=%#llx queue=%#llx",
                 (unsigned long long)p->vk_device, (unsigned long long)p->vk_queue);
        return STATUS_UNSUCCESSFUL;
    }
    /* Proton 11 win32u loads libvulkan.so.1 RTLD_LOCAL. RTLD_DEFAULT can
     * return Android's system loader, which does not own this VkDevice. */
    PFN_vkGetDeviceProcAddr gdpa = NULL;
    void *loader = dlopen("libvulkan.so.1", RTLD_NOW | RTLD_NOLOAD);
    if (loader) {
        gdpa = (PFN_vkGetDeviceProcAddr)dlsym(loader, "vkGetDeviceProcAddr");
        dlclose(loader); /* win32u retains its reference for the device lifetime */
    }
    if (!gdpa && (p->use_turnip_enabler_fallback & 1u)) {
        typedef int (*PFN_get_last)(VkInstance *, VkPhysicalDevice *, VkDevice *, PFN_vkGetDeviceProcAddr *);
        PFN_get_last fn = (PFN_get_last)dlsym(RTLD_DEFAULT, "stratos_turnip_get_last_device");
        VkDevice dev = NULL;
        if (!fn || !fn(NULL, NULL, &dev, &gdpa) || (uint64_t)(uintptr_t)dev != g.vk_device)
            gdpa = NULL;
    }
    if (!gdpa) {
        SXR_LOGE("Cannot resolve vkGetDeviceProcAddr for win32u's Vulkan loader");
        return STATUS_UNSUCCESSFUL;
    }
    if (!init_vk_procs_and_sync(gdpa)) {
        return STATUS_UNSUCCESSFUL;
    }
    p->use_turnip_enabler_fallback = (p->use_turnip_enabler_fallback & 1u) | probe_depth_ahb_caps();
#else
    p->use_turnip_enabler_fallback = (p->use_turnip_enabler_fallback & 1u) | SXR_DEPTH_CAP_ALL;
#endif
    p->out_resolved_device = g.vk_device;
    return STATUS_SUCCESS;
}

static NTSTATUS op_create_buffer(void *args) {
    struct sxr_create_buffer_params *p = (struct sxr_create_buffer_params *)args;
    if (!p || g.sock < 0 || g.next_slot >= STRATOS_XR_MAX_SLOTS) return STATUS_INVALID_PARAMETER;
    uint32_t slot = g.next_slot++;
    struct sxr_slot *s = &g.slots[slot];
    memset(s, 0, sizeof(*s));
    s->used = 1;
    s->width = p->width;
    s->height = p->height;
    s->array_size = p->array_size ? p->array_size : 1u;
    if (s->array_size > 2u) s->array_size = 2u;
    s->ahb_format = p->ahb_format;
    s->is_depth = p->is_depth;

    uint64_t usage = (1ULL << 8) /* GPU_SAMPLED_IMAGE */ | (1ULL << 9) /* GPU_FRAMEBUFFER */;

    for (uint32_t l = 0; l < s->array_size; l++) {
#ifndef STRATOS_XR_HOST_TEST
        if (!g.vk_ready) {
            SXR_LOGE("op_create_buffer called before Turnip VkDevice bound");
            destroy_slot_resources(s);
            return STATUS_UNSUCCESSFUL;
        }
        uint32_t native_fmt = ahb_format_to_native(p->ahb_format, p->is_depth);
        AHardwareBuffer_Desc desc;
        memset(&desc, 0, sizeof(desc));
        desc.width = p->width;
        desc.height = p->height;
        desc.layers = 1u;
        desc.format = native_fmt;
        desc.usage = usage;
        AHardwareBuffer *ahb = NULL;
        if (AHardwareBuffer_allocate(&desc, &ahb) != 0 || !ahb) {
            SXR_LOGE("AHardwareBuffer_allocate(%ux%u fmt=%u) failed", p->width, p->height, native_fmt);
            destroy_slot_resources(s);
            return STATUS_UNSUCCESSFUL;
        }
        s->ahb[l] = ahb;

        VkImage img = VK_NULL_HANDLE;
        VkDeviceMemory mem = VK_NULL_HANDLE;
        if (import_ahb_to_vk(ahb, p->width, p->height, p->is_depth, native_fmt, &img, &mem) != 0) {
            destroy_slot_resources(s);
            return STATUS_UNSUCCESSFUL;
        }
        s->img[l] = img;
        s->mem[l] = mem;
        s->vk_images[l] = (uint64_t)(uintptr_t)img;
#else
        s->vk_images[l] = 0x564B494D00000000ULL | ((uint64_t)slot << 8) | l;
#endif
        struct wxr_v3_buffer bm;
        memset(&bm, 0, sizeof(bm));
        bm.hdr.type = WXR_DIRECT_V3_BUFFER;
        bm.hdr.version = WXR_DIRECT_V3_VERSION;
        bm.hdr.payload_size = (uint32_t)(sizeof(bm) - sizeof(bm.hdr));
        bm.slot = slot;
        bm.layer = l;
        bm.width = p->width;
        bm.height = p->height;
#ifndef STRATOS_XR_HOST_TEST
        bm.ahb_format = native_fmt;
#else
        bm.ahb_format = p->ahb_format;
#endif
        bm.is_depth = p->is_depth;
        bm.ahb_usage = usage;

        if (send_msg_fds(g.sock, &bm, sizeof(bm), NULL, 0) != 0) {
#ifndef STRATOS_XR_HOST_TEST
            destroy_slot_resources(s);
#endif
            return STATUS_UNSUCCESSFUL;
        }
#ifndef STRATOS_XR_HOST_TEST
        if (AHardwareBuffer_sendHandleToUnixSocket(s->ahb[l], g.sock) != 0) {
            SXR_LOGE("AHardwareBuffer_sendHandleToUnixSocket failed");
            destroy_slot_resources(s);
            return STATUS_UNSUCCESSFUL;
        }
#endif
        p->out_vk_images[l] = s->vk_images[l];
    }
#ifndef STRATOS_XR_HOST_TEST
    SXR_LOGI("AHB registered slot=%u size=%ux%u depth=%u", slot, p->width, p->height, p->is_depth);
#endif
    p->out_slot = slot;
    return STATUS_SUCCESS;
}

static NTSTATUS op_destroy_buf(void *args) {
    struct sxr_destroy_buf_params *p = (struct sxr_destroy_buf_params *)args;
    if (!p || p->slot >= STRATOS_XR_MAX_SLOTS) return STATUS_INVALID_PARAMETER;
#ifndef STRATOS_XR_HOST_TEST
    destroy_slot_resources(&g.slots[p->slot]);
#else
    g.slots[p->slot].used = 0;
#endif
    return STATUS_SUCCESS;
}

static NTSTATUS op_read_gaze(void *args) {
    struct sxr_read_gaze_params *p = (struct sxr_read_gaze_params *)args;
    if (!p) return STATUS_INVALID_PARAMETER;
    p->out_valid = g.gaze_shm ? (uint32_t)stratos_gaze_shm_read(g.gaze_shm, &p->out_state) : 0u;
    return STATUS_SUCCESS;
}

static NTSTATUS op_end_frame(void *args) {
    struct sxr_end_frame_params *p = (struct sxr_end_frame_params *)args;
    if (!p || g.sock < 0) return STATUS_INVALID_PARAMETER;
    p->out_released_frames = 0u;
    p->out_had_sync_fd = 0u;
    uint32_t r = p->frame.ring_index;
    if (r >= g.ring_size || !p->frame.frame_id ||
        g.pending_frame[r] || g.release_sync_fd[r] >= 0) return STATUS_INVALID_PARAMETER;

    int sync_fd = -1;
    size_t nfds = 0;
#ifndef STRATOS_XR_HOST_TEST
    if (export_acquire_sync_fd(r, &sync_fd)) return STATUS_UNSUCCESSFUL;
    if (sync_fd >= 0) {
        nfds = 1;
        p->frame.fd_count = 1u;
        for (uint32_t i = 0; i < p->frame.view_count && i < WXR_DIRECT_V3_MAX_VIEWS; i++) {
            p->frame.views[i].acquire_fd_index = 0u;
        }
        for (uint32_t i = 0; i < p->frame.quad_count && i < WXR_DIRECT_V3_MAX_QUADS; i++) {
            p->frame.quads[i].acquire_fd_index = 0u;
        }
    }
#endif
    int rc = send_msg_fds(g.sock, &p->frame, sizeof(p->frame), nfds ? &sync_fd : NULL, nfds);
    if (sync_fd >= 0) close(sync_fd);
    if (rc == 0) g.pending_frame[r] = p->frame.frame_id;
#ifndef STRATOS_XR_HOST_TEST
    if (rc != 0) SXR_LOGE("Direct frame send failed: %s", strerror(errno));
    else if (p->frame.frame_id == 1 || p->frame.frame_id % 180 == 0)
        SXR_LOGI("Direct frame=%llu views=%u sync_fds=%u", (unsigned long long)p->frame.frame_id,
                 p->frame.view_count, p->frame.fd_count);
#endif
    return rc == 0 ? STATUS_SUCCESS : STATUS_UNSUCCESSFUL;
}

static int64_t monotonic_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

static NTSTATUS op_wait_ring(void *args) {
    struct sxr_wait_ring_params *p = args;
    if (!p || g.sock < 0 || p->ring_index >= g.ring_size)
        return STATUS_INVALID_PARAMETER;
    uint32_t r = p->ring_index;
    p->out_waited = p->out_status = 0;
    if (!g.pending_frame[r] && g.release_sync_fd[r] < 0) return STATUS_SUCCESS;

    /* One budget covers both the RELEASE packet and GPU completion. Timeout
     * leaves ownership intact so xrWaitSwapchainImage can be retried. */
    int64_t deadline = monotonic_ns() + (int64_t)p->timeout_ms * 1000000;
    p->out_waited = 1;
    while (g.pending_frame[r] || g.release_sync_fd[r] >= 0) {
        struct pollfd fd = { .fd = g.pending_frame[r] ? g.sock : g.release_sync_fd[r],
                             .events = POLLIN };
        int64_t left = deadline - monotonic_ns();
        int64_t ms = left > 0 ? (left + 999999) / 1000000 : 0;
        int timeout = p->timeout_ms == UINT32_MAX ? -1 : (ms > INT32_MAX ? INT32_MAX : (int)ms);
        int rc = poll(&fd, 1, timeout);
        if (rc < 0 && errno == EINTR) continue;
        if (!rc) {
            if (ms > INT32_MAX) continue;
            p->out_status = 1;
            return STATUS_SUCCESS;
        }
        if (rc < 0 || !(fd.revents & POLLIN) || (fd.revents & (POLLERR | POLLNVAL)))
            return STATUS_UNSUCCESSFUL;
        if (g.pending_frame[r]) {
            if (receive_release() < 0) return STATUS_UNSUCCESSFUL;
        } else {
            close(g.release_sync_fd[r]);
            g.release_sync_fd[r] = -1;
        }
    }
    return STATUS_SUCCESS;
}

#ifndef STRATOS_XR_HOST_TEST
const unixlib_entry_t __wine_unix_call_funcs[] = {
    op_connect,
    op_disconnect,
    op_bind_device,
    op_create_buffer,
    op_destroy_buf,
    op_read_gaze,
    op_end_frame,
    op_wait_ring,
};
#else
int32_t stratos_xr_host_unix_call(unsigned int code, void *args) {
    switch (code) {
    case STRATOS_XR_OP_CONNECT:       return op_connect(args);
    case STRATOS_XR_OP_DISCONNECT:    return op_disconnect(args);
    case STRATOS_XR_OP_BIND_DEVICE:   return op_bind_device(args);
    case STRATOS_XR_OP_CREATE_BUFFER: return op_create_buffer(args);
    case STRATOS_XR_OP_DESTROY_BUF:   return op_destroy_buf(args);
    case STRATOS_XR_OP_READ_GAZE:     return op_read_gaze(args);
    case STRATOS_XR_OP_END_FRAME:     return op_end_frame(args);
    case STRATOS_XR_OP_WAIT_RING:     return op_wait_ring(args);
    default: return STATUS_INVALID_PARAMETER;
    }
}
#endif
