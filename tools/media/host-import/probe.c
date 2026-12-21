/* Query and exercise Vulkan host allocation import using private host pages. */
#define _DEFAULT_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <vulkan/vulkan.h>

enum { PASS = 0, ERROR = 2, UNSUPPORTED = 3 };
enum { BUFFER_BYTES = 4096, MAX_HOST_BYTES = 1024 * 1024, MAX_EXTENSIONS = 1024 };
static const VkExternalMemoryHandleTypeFlagBits host_allocation =
    VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT;

static int unsupported(const char *reason)
{
    printf("result=unsupported reason=%s\n", reason);
    return UNSUPPORTED;
}

static int error(const char *stage, const char *reason)
{
    fprintf(stderr, "result=error stage=%s reason=%s\n", stage, reason);
    return ERROR;
}

static int vk_error(const char *stage, VkResult result)
{
    fprintf(stderr, "result=error stage=%s vk_result=%d\n", stage, (int)result);
    return ERROR;
}

#define VK_CHECK(stage, call) do { \
    VkResult result_ = (call); \
    if (result_ != VK_SUCCESS) { status = vk_error(stage, result_); goto done; } \
} while (0)

static VkResult extension_list(VkPhysicalDevice gpu, uint32_t *count, VkExtensionProperties **out)
{
    VkResult result = gpu ? vkEnumerateDeviceExtensionProperties(gpu, NULL, count, NULL)
                          : vkEnumerateInstanceExtensionProperties(NULL, count, NULL);
    if (result != VK_SUCCESS || !*count) return result;
    if (*count > MAX_EXTENSIONS) return VK_ERROR_OUT_OF_HOST_MEMORY;
    *out = calloc(*count, sizeof(**out));
    if (!*out) return VK_ERROR_OUT_OF_HOST_MEMORY;
    return gpu ? vkEnumerateDeviceExtensionProperties(gpu, NULL, count, *out)
               : vkEnumerateInstanceExtensionProperties(NULL, count, *out);
}

static bool has_extension(const VkExtensionProperties *extensions, uint32_t count, const char *name)
{
    for (uint32_t i = 0; i < count; ++i)
        if (!strcmp(extensions[i].extensionName, name)) return true;
    return false;
}

static VkPhysicalDevice select_device(const VkPhysicalDevice *devices, uint32_t count,
                                      VkPhysicalDeviceProperties *selected, uint32_t *family)
{
    for (uint32_t i = 0; i < count; ++i) {
        VkPhysicalDeviceProperties props;
        vkGetPhysicalDeviceProperties(devices[i], &props);
        if (props.vendorID != 0x5143 || props.deviceType != VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ||
            (!strstr(props.deviceName, "Adreno") && !strstr(props.deviceName, "Turnip"))) continue;
        uint32_t queues = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &queues, NULL);
        if (!queues || queues > 64) continue;
        VkQueueFamilyProperties families[64];
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &queues, families);
        for (uint32_t j = 0; j < queues; ++j) {
            if (!(families[j].queueFlags & VK_QUEUE_COMPUTE_BIT) || !families[j].queueCount) continue;
            *selected = props;
            *family = j;
            return devices[i];
        }
    }
    return VK_NULL_HANDLE;
}

static bool power_of_two(uint64_t value)
{
    return value && !(value & (value - 1));
}

static int choose_memory_type(VkPhysicalDevice gpu, uint32_t allowed)
{
    VkPhysicalDeviceMemoryProperties properties;
    vkGetPhysicalDeviceMemoryProperties(gpu, &properties);
    int best = -1, best_score = -1;
    for (uint32_t i = 0; i < properties.memoryTypeCount; ++i) {
        const VkMemoryType type = properties.memoryTypes[i];
        bool compatible = (allowed & (UINT32_C(1) << i)) &&
            !(type.propertyFlags & (VK_MEMORY_PROPERTY_PROTECTED_BIT | VK_MEMORY_PROPERTY_LAZILY_ALLOCATED_BIT));
        printf("memory_type=%u flags=0x%08x heap=%u usable=%d\n", i, type.propertyFlags,
               type.heapIndex, compatible);
        if (!compatible) continue;
        int score = 4 * !!(type.propertyFlags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) +
                    2 * !!(type.propertyFlags & VK_MEMORY_PROPERTY_HOST_CACHED_BIT) +
                        !!(type.propertyFlags & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
        if (score > best_score) {
            best = (int)i;
            best_score = score;
        }
    }
    return best;
}

int main(void)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    int status = ERROR;
    VkInstance instance = VK_NULL_HANDLE;
    VkDevice device = VK_NULL_HANDLE;
    VkBuffer buffer = VK_NULL_HANDLE;
    VkDeviceMemory memory = VK_NULL_HANDLE;
    VkExtensionProperties *instance_extensions = NULL, *device_extensions = NULL;
    void *mapping = MAP_FAILED;
    size_t mapping_size = 0;

    uint32_t loader = VK_API_VERSION_1_0;
    PFN_vkEnumerateInstanceVersion enumerate_version = (PFN_vkEnumerateInstanceVersion)
        vkGetInstanceProcAddr(VK_NULL_HANDLE, "vkEnumerateInstanceVersion");
    if (enumerate_version) VK_CHECK("vkEnumerateInstanceVersion", enumerate_version(&loader));
    uint32_t api = loader < VK_API_VERSION_1_2 ? loader : VK_API_VERSION_1_2;
    printf("loader_api=0x%08x requested_api=0x%08x\n", loader, api);

    uint32_t instance_count = 0;
    VK_CHECK("vkEnumerateInstanceExtensionProperties", extension_list(VK_NULL_HANDLE, &instance_count,
                                                                       &instance_extensions));
    const char *const khr_instance[] = {VK_KHR_GET_PHYSICAL_DEVICE_PROPERTIES_2_EXTENSION_NAME,
                                        VK_KHR_EXTERNAL_MEMORY_CAPABILITIES_EXTENSION_NAME};
    bool khr_queries = has_extension(instance_extensions, instance_count, khr_instance[0]) &&
                       has_extension(instance_extensions, instance_count, khr_instance[1]);
    const VkApplicationInfo application = {.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
        .pApplicationName = "Stratos Vulkan host import probe", .apiVersion = api};
    const VkInstanceCreateInfo instance_info = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
        .pApplicationInfo = &application, .enabledExtensionCount = khr_queries ? 2 : 0,
        .ppEnabledExtensionNames = khr_queries ? khr_instance : NULL};
    VK_CHECK("vkCreateInstance", vkCreateInstance(&instance_info, NULL, &instance));

    VkPhysicalDevice devices[64];
    uint32_t device_count = 0;
    VK_CHECK("vkEnumeratePhysicalDevices.count", vkEnumeratePhysicalDevices(instance, &device_count, NULL));
    if (!device_count) {
        status = unsupported("no_vulkan_device");
        goto done;
    }
    if (device_count > sizeof(devices) / sizeof(devices[0])) {
        status = error("vkEnumeratePhysicalDevices", "device_inventory_too_large");
        goto done;
    }
    VK_CHECK("vkEnumeratePhysicalDevices.list", vkEnumeratePhysicalDevices(instance, &device_count, devices));
    uint32_t family;
    VkPhysicalDeviceProperties props;
    VkPhysicalDevice gpu = select_device(devices, device_count, &props, &family);
    if (!gpu) {
        status = unsupported("no_adreno_compute_device");
        goto done;
    }
    printf("gpu=\"%s\" vendor=0x%04x device=0x%04x driver=0x%08x api=0x%08x queue=%u\n",
           props.deviceName, props.vendorID, props.deviceID, props.driverVersion, props.apiVersion, family);

    uint32_t extension_count = 0;
    VK_CHECK("vkEnumerateDeviceExtensionProperties", extension_list(gpu, &extension_count, &device_extensions));
    bool host_supported = has_extension(device_extensions, extension_count, VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME);
    printf("extension=%s supported=%d\n", VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME, host_supported);
    if (!host_supported) {
        status = unsupported("external_memory_host_extension_missing");
        goto done;
    }

    bool core11 = api >= VK_API_VERSION_1_1 && props.apiVersion >= VK_API_VERSION_1_1;
    bool khr_memory = has_extension(device_extensions, extension_count, VK_KHR_EXTERNAL_MEMORY_EXTENSION_NAME);
    if (!core11 && !(khr_queries && khr_memory)) {
        status = unsupported("external_memory_dependency_missing");
        goto done;
    }
    PFN_vkGetPhysicalDeviceProperties2 properties2 = (PFN_vkGetPhysicalDeviceProperties2)
        vkGetInstanceProcAddr(instance, core11 ? "vkGetPhysicalDeviceProperties2" : "vkGetPhysicalDeviceProperties2KHR");
    PFN_vkGetPhysicalDeviceExternalBufferProperties external_buffer = (PFN_vkGetPhysicalDeviceExternalBufferProperties)
        vkGetInstanceProcAddr(instance, core11 ? "vkGetPhysicalDeviceExternalBufferProperties" :
                                                "vkGetPhysicalDeviceExternalBufferPropertiesKHR");
    if (!properties2 || !external_buffer) {
        status = error("instance_dispatch", "external_memory_entry_point_missing");
        goto done;
    }

    bool driver_properties = (api >= VK_API_VERSION_1_2 && props.apiVersion >= VK_API_VERSION_1_2) ||
        has_extension(device_extensions, extension_count, VK_KHR_DRIVER_PROPERTIES_EXTENSION_NAME);
    VkPhysicalDeviceDriverProperties driver = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DRIVER_PROPERTIES};
    VkPhysicalDeviceExternalMemoryHostPropertiesEXT host = {
        .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_MEMORY_HOST_PROPERTIES_EXT,
        .pNext = driver_properties ? &driver : NULL,
    };
    VkPhysicalDeviceProperties2 props2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &host};
    properties2(gpu, &props2);
    if (driver_properties)
        printf("driver_id=%u driver_name=\"%s\" driver_info=\"%s\"\n", (unsigned)driver.driverID,
               driver.driverName, driver.driverInfo);

    const VkPhysicalDeviceExternalBufferInfo storage = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_BUFFER_INFO,
        .usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, .handleType = host_allocation};
    VkExternalBufferProperties external = {.sType = VK_STRUCTURE_TYPE_EXTERNAL_BUFFER_PROPERTIES};
    external_buffer(gpu, &storage, &external);
    const VkExternalMemoryProperties capabilities = external.externalMemoryProperties;
    bool importable = (capabilities.externalMemoryFeatures & VK_EXTERNAL_MEMORY_FEATURE_IMPORTABLE_BIT) != 0;
    bool dedicated_only = (capabilities.externalMemoryFeatures & VK_EXTERNAL_MEMORY_FEATURE_DEDICATED_ONLY_BIT) != 0;
    printf("buffer_usage=storage handle_type=host_allocation importable=%d dedicated_only=%d "
           "external_features=0x%08x compatible_handles=0x%08x min_host_alignment=%" PRIu64 "\n",
           importable, dedicated_only, capabilities.externalMemoryFeatures, capabilities.compatibleHandleTypes,
           (uint64_t)host.minImportedHostPointerAlignment);
    if (!importable || !(capabilities.compatibleHandleTypes & host_allocation)) {
        status = unsupported("storage_buffer_host_allocation_not_importable");
        goto done;
    }
    if (dedicated_only) {
        status = unsupported("storage_buffer_requires_dedicated_allocation");
        goto done;
    }

    long page_size = sysconf(_SC_PAGESIZE);
    uint64_t min_alignment = host.minImportedHostPointerAlignment;
    if (page_size <= 0 || !power_of_two((uint64_t)page_size) || !power_of_two(min_alignment) ||
        min_alignment > MAX_HOST_BYTES || page_size > MAX_HOST_BYTES) {
        status = error("host_alignment", "invalid_or_excessive_alignment");
        goto done;
    }
    size_t alignment = min_alignment > (uint64_t)page_size ? (size_t)min_alignment : (size_t)page_size;

    const float priority = 1.0f;
    const VkDeviceQueueCreateInfo queue = {.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
        .queueFamilyIndex = family, .queueCount = 1, .pQueuePriorities = &priority};
    const char *const device_names[] = {VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME, VK_KHR_EXTERNAL_MEMORY_EXTENSION_NAME};
    const VkDeviceCreateInfo device_info = {.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
        .queueCreateInfoCount = 1, .pQueueCreateInfos = &queue, .enabledExtensionCount = core11 ? 1 : 2,
        .ppEnabledExtensionNames = device_names};
    VK_CHECK("vkCreateDevice", vkCreateDevice(gpu, &device_info, NULL, &device));
    PFN_vkGetMemoryHostPointerPropertiesEXT pointer_properties = (PFN_vkGetMemoryHostPointerPropertiesEXT)
        vkGetDeviceProcAddr(device, "vkGetMemoryHostPointerPropertiesEXT");
    if (!pointer_properties) {
        status = error("device_dispatch", "host_pointer_properties_entry_point_missing");
        goto done;
    }

    const VkExternalMemoryBufferCreateInfo external_create = {.sType = VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO,
        .handleTypes = host_allocation};
    const VkBufferCreateInfo buffer_info = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
        .pNext = &external_create, .size = BUFFER_BYTES, .usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT,
        .sharingMode = VK_SHARING_MODE_EXCLUSIVE};
    VK_CHECK("vkCreateBuffer", vkCreateBuffer(device, &buffer_info, NULL, &buffer));

    VkMemoryRequirements req;
    if (core11) {
        PFN_vkGetBufferMemoryRequirements2 buffer_requirements = (PFN_vkGetBufferMemoryRequirements2)
            vkGetDeviceProcAddr(device, "vkGetBufferMemoryRequirements2");
        if (!buffer_requirements) {
            status = error("device_dispatch", "buffer_requirements_entry_point_missing");
            goto done;
        }
        VkMemoryDedicatedRequirements dedicated = {.sType = VK_STRUCTURE_TYPE_MEMORY_DEDICATED_REQUIREMENTS};
        VkMemoryRequirements2 requirements = {.sType = VK_STRUCTURE_TYPE_MEMORY_REQUIREMENTS_2, .pNext = &dedicated};
        const VkBufferMemoryRequirementsInfo2 info = {.sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_REQUIREMENTS_INFO_2,
            .buffer = buffer};
        buffer_requirements(device, &info, &requirements);
        if (dedicated.requiresDedicatedAllocation) {
            status = unsupported("storage_buffer_requires_dedicated_allocation");
            goto done;
        }
        req = requirements.memoryRequirements;
    } else {
        vkGetBufferMemoryRequirements(device, buffer, &req);
    }
    printf("buffer_bytes=%u requirement_bytes=%" PRIu64 " buffer_alignment=%" PRIu64 " buffer_memory_types=0x%08x\n",
           (unsigned)BUFFER_BYTES, (uint64_t)req.size, (uint64_t)req.alignment, req.memoryTypeBits);
    if (req.size < BUFFER_BYTES || req.size > MAX_HOST_BYTES) {
        status = error("buffer_memory_requirements", "invalid_or_excessive_allocation_size");
        goto done;
    }

    /* Keep whole private pages around the aligned imported range. */
    size_t bytes = ((size_t)req.size + alignment - 1) & ~(alignment - 1);
    mapping_size = bytes + alignment - (size_t)page_size;
    mapping = mmap(NULL, mapping_size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (mapping == MAP_FAILED) {
        fprintf(stderr, "result=error stage=mmap errno=%d\n", errno);
        goto done;
    }
    uintptr_t address = ((uintptr_t)mapping + alignment - 1) & ~(uintptr_t)(alignment - 1);
    void *pointer = (void *)address;
    memset(pointer, 0x5a, bytes);

    VkMemoryHostPointerPropertiesEXT pointer_props = {.sType = VK_STRUCTURE_TYPE_MEMORY_HOST_POINTER_PROPERTIES_EXT};
    VK_CHECK("vkGetMemoryHostPointerPropertiesEXT", pointer_properties(device, host_allocation, pointer, &pointer_props));
    uint32_t allowed = pointer_props.memoryTypeBits & req.memoryTypeBits;
    printf("host_memory_types=0x%08x intersection=0x%08x private_bytes=%zu private_alignment=%zu\n",
           pointer_props.memoryTypeBits, allowed, bytes, alignment);
    int index = choose_memory_type(gpu, allowed);
    if (index < 0) {
        status = unsupported("no_compatible_host_storage_memory_type");
        goto done;
    }
    printf("selected_memory_type=%d\n", index);

    const VkImportMemoryHostPointerInfoEXT import = {.sType = VK_STRUCTURE_TYPE_IMPORT_MEMORY_HOST_POINTER_INFO_EXT,
        .handleType = host_allocation, .pHostPointer = pointer};
    const VkMemoryAllocateInfo allocation = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
        .pNext = &import, .allocationSize = bytes, .memoryTypeIndex = (uint32_t)index};
    VK_CHECK("vkAllocateMemory.host_import", vkAllocateMemory(device, &allocation, NULL, &memory));
    VK_CHECK("vkBindBufferMemory.host_import", vkBindBufferMemory(device, buffer, memory, 0));

    puts("result=pass host_allocation_imported=1 storage_buffer_bound=1");
    status = PASS;

done:
    if (buffer) vkDestroyBuffer(device, buffer, NULL);
    if (memory) vkFreeMemory(device, memory, NULL);
    if (mapping != MAP_FAILED) munmap(mapping, mapping_size);
    if (device) vkDestroyDevice(device, NULL);
    if (instance) vkDestroyInstance(instance, NULL);
    free(device_extensions);
    free(instance_extensions);
    return status;
}
