# StratosXR Patches (`patches/`)

本目录用于归档需要应用到上游组件或 `.wcp` 构建流程中的独立补丁集（便于在上游升级时清晰审计和 rebase）：

- `wineopenxr/`：基于 GE-Proton `wineopenxr_decouple` 的去 SteamVR 化及 Android OpenXR Loader 直连参考补丁（最终直接合入 `external/Proton` fork 的自定义分支）。
- `vkd3d-proton/`：`VK_ANDROID_external_memory_android_hardware_buffer` 设备扩展注入与 Swapchain `VkImage` 包装补丁。
- `turnip-gen8/`：（按需）针对 3nm 骁龙至尊处理器 Adreno Gen8 GPU 在 MSFS 2024 SM 6.6+ 着色器下的驱动修复补丁。
