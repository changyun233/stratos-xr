# StratosXR Zero-Copy OpenXR Bridge (`bridge/`)

本目录用于存放连接容器内 **Proton 11 `wineopenxr` / `vkd3d-proton`** 与宿主侧 **PICO OS 6 Native OpenXR (`libopenxr_loader.so`)** 的零拷贝桥接层与扩展适配代码。

## 核心数据通路

1. **DX12 → Vulkan 零拷贝交换链 (`AHardwareBuffer`)**
   - MSFS 2024 在容器内通过 `XR_KHR_D3D12_enable` 请求创建 VR 会话与双目/四视图 Swapchain。
   - 去 SteamVR 化后的 `external/Proton/wineopenxr`（编译为 ARM64EC + Native ARM64 `unixlib`）通过 `vkd3d-proton` 互操作接口提取底层 `VkInstance` / `VkDevice` / `VkQueue`。
   - 向 PICO OS 6 原生 `libopenxr_loader.so` 发起 `XR_KHR_vulkan_enable2` 会话，由 PICO 空间合成器分配基于 Android `AHardwareBuffer`（`VK_ANDROID_external_memory_android_hardware_buffer`）的 `VkImage`。
   - `vkd3d-proton` 直接将该 `VkImage` 包装为 `ID3D12Resource`，实现 **0 次 CPU/GPU 帧拷贝**。

2. **PICO Luna 眼动追踪与原生 Quad-Views 注视点渲染直通**
   - 宿主 APK (`external/WinlatorXR`) 申请 PICO OS 6 眼动权限与独占沉浸模式（挂起 Shared Space 释放 ~2.5GB 内存）。
   - 桥接层向上透传 `XR_EXT_eye_gaze_interaction`（来自 PICO Luna 协处理器 10ms 眼动数据）与 `XR_VARJO_quad_views` / OpenXR 1.1 Foveated Inset。
   - 激活 MSFS 2024 内置 **Foveated Rendering (Quad Views)**，将双目 `3840×3552`（2730 万像素）削减至约 585 万有效渲染像素（降幅 ~78.5%），同时保持注视焦点 ~45 PPD 的航电仪表清晰度。

3. **深度层与 36→72Hz / 45→90Hz 异步空间插帧**
   - 透传 `XR_KHR_composition_layer_depth`，利用 PICO Spatial Engine 硬件运动插帧补足帧率。
