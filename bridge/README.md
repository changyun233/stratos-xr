# StratosXR Zero-Copy OpenXR Bridge (`bridge/`)

本目录用于存放连接容器内 **Proton 11 `wineopenxr` / `vkd3d-proton`** 与宿主侧 **PICO OS 6 Native OpenXR (`libopenxr_loader.so`)** 的零拷贝桥接层与扩展适配代码。

[当前实测路径](../docs/PHASE2.md) 使用 OXRWXR v41 的 D3D12 预览窗口。下述零拷贝、四视图和补帧仍是目标。

## 目标数据通路

1. **DX12 → Vulkan 零拷贝交换链 (`AHardwareBuffer`)**
   - MSFS 2024 在容器内通过 `XR_KHR_D3D12_enable` 请求创建 VR 会话与双目/四视图 Swapchain。
   - 去 SteamVR 化后的 `external/Proton/wineopenxr`（编译为 ARM64EC + Native ARM64 `unixlib`）通过 `vkd3d-proton` 互操作接口提取底层 `VkInstance` / `VkDevice` / `VkQueue`。
   - 为交换链图像分配 Android `AHardwareBuffer`，经 `VK_ANDROID_external_memory_android_hardware_buffer` 在 vkd3d-proton 自己的 Turnip 设备上导入。用 `ID3D12DeviceExt1::CreateResourceFromBorrowedHandle` 包装该设备的 `VkImage`。
   - 经 `@winlatorxr.direct` 将每个缓冲区传给宿主一次。宿主在自己的高通设备上导入同一个 AHardwareBuffer。不得跨设备传递 VkImage 或 Turnip 的私有内存文件描述符。帧间通过 `SCM_RIGHTS` 传递 `SYNC_FD`，双向确认生产和消费完成后再复用。
   - 宿主负责 PICO OpenXR 会话。单独测量宿主向合成器提交时是否需要额外复制，不能由 AHardwareBuffer 导入成功推断全程零拷贝。

2. **PICO Luna 眼动追踪与原生 Quad-Views 注视点渲染直通**
   - 宿主 APK (`external/WinlatorXR`) 申请 PICO OS 6 眼动权限与独占沉浸模式（挂起 Shared Space 释放 ~2.5GB 内存）。
   - 桥接层向上透传 `XR_EXT_eye_gaze_interaction`（来自 PICO Luna 协处理器 10ms 眼动数据）与 `XR_VARJO_quad_views` / OpenXR 1.1 Foveated Inset。
   - 激活 MSFS 2024 内置 **Foveated Rendering (Quad Views)**，将双目 `3840×3552`（2730 万像素）削减至约 585 万有效渲染像素（降幅 ~78.5%），同时保持注视焦点 ~45 PPD 的航电仪表清晰度。

3. **深度层与 36→72Hz / 45→90Hz 异步空间插帧**
   - 透传 `XR_KHR_composition_layer_depth`，利用 PICO Spatial Engine 硬件运动插帧补足帧率。
