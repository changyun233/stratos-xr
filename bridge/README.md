# StratosXR Zero-Copy OpenXR Bridge (`bridge/`)

[2026-12-24 真机四视图结果、复现步骤和轻量 Steam 认证诊断](../docs/DIRECT_PICO.md)

本目录存放连接容器内 **Proton 11 `stratos_xr` / `vkd3d-proton`** 与宿主侧 **PICO OS 6 Native OpenXR (`libxr.so` / `libopenxr_loader.so`)** 的 `WXR_DIRECT_V3` 零拷贝 Quad-Views 桥接协议与双端实现。

[历史 2D/预览实测路径](../docs/PHASE2.md) 使用 OXRWXR v41。PICO OS 6.4.0 / Adreno 840 的 SR 与插帧实机调研结论见 [PICO_QUALCOMM_SR_INTERP.md](../docs/PICO_QUALCOMM_SR_INTERP.md)。

## 双缓冲同步验证

容器和宿主要配套更新。每帧共用一个生产端栅栏。容器按帧号和缓冲区索引匹配 `RELEASE`，收到归还消息并等到栅栏完成后才能复用。等待超时可重试。宿主跳过未采样的帧时原样返还生产端栅栏，绘制后无法导出 EGL 栅栏时才调用 `glFinish()`。

```bash
bash tests/test-stratos-xr-bridge.sh
# 可选，在已连接的单台 Android 设备临时目录中重复 IPC 测试
STRATOS_TEST_ANDROID=1 bash tests/test-stratos-xr-bridge.sh
```

测试通过模拟合成器和 eventfd 覆盖延迟归还、超时重试、乱序归还和无栅栏归还。它不运行 Wine、Turnip 或 PICO 合成器。下图描述目标链路，深度层、插帧和实际帧率仍需另行验证。

## Track 2 架构（Stage A + Stage B）

```text
MSFS 2024 (Steam Win32 / D3D12)
  │  OpenXR 1.x: XR_KHR_D3D12_enable, XR_VARJO_quad_views,
  │              XR_EXT_eye_gaze_interaction, XR_KHR_composition_layer_depth
  ▼
stratos_xr.dll (ARM64EC PE)  ◄── __wine_unix_call_dispatcher ──►  stratos_xr.so (Bionic ARM64)
  │  vkd3d-proton (d3d12core.dll + vkd3d-ahb-interop.patch)           │
  │  libstratos_turnip_ahb.so (LD_PRELOAD, STRATOS_XR_AHB=1)          │ AHardwareBuffer (2-ring)
  │  ID3D12DeviceExt1::CreateResourceFromBorrowedHandle               │ + SYNC_FD (SCM_RIGHTS)
  ▼                                                                   ▼
Turnip Gen8 V37 VkDevice (per-process, zero foreign FD leak)   @winlatorxr.direct (WXR_DIRECT_V3)
                                                                      │
                                 ┌────────────────────────────────────┘
                                 ▼
                  Host :vr_process (libxr.so, Qualcomm Adreno 840)
                    ├── stratos_xr_gaze_shm (112 B seqlock, 10ms Luna gaze -> container)
                    ├── Stage A: stratos_quad_sgsr1 (SGSR v1 + 2.5° cosine alpha feather)
                    │            + 2 stacked XrCompositionLayerProjection
                    │            + XrCompositionLayerDepthInfoKHR (Pampas Depth-PTW)
                    │            + XrCompositionLayerSettingsFB (SR XOR Sharpen)
                    └── Stage B (opt-in STRATOS_XR_SPACEWARP=1):
                                 qcom_spacewarp_mv (VK_QCOM_image_processing2
                                 textureBlockMatch2 + cockpit zero-MV fallback)
                                 -> XrCompositionLayerSpaceWarpInfoFB
```

## 协议与关键文件

* **`bridge/wxr_direct_v3.h`**：严格定宽 LLP64/LP64 共享协议头（`WXR_DIRECT_V3_VERSION = 3`，`MAX_VIEWS = 4`，`MAX_QUADS = 4`，`RING_SIZE = 2`，`MAX_FDS = 12`）。包含 `HELLO` / `WELCOME` / `BUFFER` / `FRAME` / `RELEASE` 消息与 `112 B` `stratos_xr_gaze_shm` 无锁 seqlock 眼动共享页（`magic = 0x53585247u`）。
* **`bridge/stratos_xr_pe.c` / `bridge/stratos_xr_unix.c`**：容器侧 OpenXR 1.x Runtime 双半实现（`stratos_xr.dll` + `stratos_xr.so`），向上暴露 `XR_VARJO_quad_views`（2 个 `960×888` 外周视图 + 2 个 `1440×1440` 注视点内插视图）、`XR_EXT_eye_gaze_interaction` 与 `XR_KHR_composition_layer_depth`。
* **`tools/android/turnip_ahb_enabler.c`**：Bionic `LD_PRELOAD` 拦截层（`STRATOS_XR_AHB=1`），绕过 shipped `winevulkan.so` 对 Android/FD 扩展的过滤，向 Turnip `VkDeviceCreateInfo` 自动补齐 `VK_ANDROID_external_memory_android_hardware_buffer`、`VK_EXT_queue_family_foreign`、`VK_KHR_external_semaphore_fd` 与 `VK_KHR_external_memory_fd`。
* **`tools/xr_host/stratos_quad_sgsr1.{h,c}`**：Stage A 单通 GLES 3.0 融合着色器（Qualcomm SGSR v1 12-tap + 2.5° 余弦边缘羽化）与 `EGL_SYNC_NATIVE_FENCE_ANDROID` 双向栅栏，以及互斥规则化的 `XrCompositionLayerSettingsFB` 构建器（`SUPER_SAMPLING` **XOR** `SHARPENING`）。
* **`tools/xr_host/qcom_blockmatch_mv.comp` / `qcom_spacewarp_mv.{h,c}`**：Stage B 可选 `VK_QCOM_image_processing2`（`textureBlockMatch2`）运动矢量合成器，带航电高对比/深度边缘零 MV 置信回退。
* **`tools/android/xr_prime_pin.{h,c}`**：在 `XR_SESSION_STATE_READY` 通过 `XR_KHR_android_thread_settings` 注册 MSFS `ACE: WinMain` / `ACE: Render Thr` 并通过 `sched_setaffinity` + `sched_getaffinity` 核验亲和性。目标为 CPU 6–7，启动期[真机复测](../docs/DIRECT_BOOT_PROFILE.md#超大核和同步后端实测)仍在 CPU 0–5，未证实获得超大核。
* **`tools/android/Stratos{Browser,LoginUri,SessionStore,SteamActivity}.java`**：无 CEF Xbox Live OAuth 本机回环回调通道（`STRATOS_XBOX_OAUTH_CALLBACK_PORT`）与 AndroidKeyStore AES-256-GCM 独立加密槽（`saveXboxGrant` / `loadXboxGrant` / `clearXboxGrant`）。

## 构建命令（全部支持离线执行）

```bash
# 1. Track 2A: vkd3d-proton AHB interop + Turnip AHB LD_PRELOAD enabler
./scripts/build-vkd3d-ahb.sh
./scripts/build-turnip-ahb-enabler.sh

# 2. Track 2B: Container zero-copy OpenXR runtime (stratos_xr.dll + stratos_xr.so + stratos_xr.json)
./scripts/build-stratos-xr-bridge.sh

# 3. Track 2D: Host :vr_process native ARM64 libraries (libxr.so + libwinlator.so + shims)
./scripts/build-pico.sh --quad-xr --native-only
```

## Stage A / Stage B 运行时开关（`scripts/vr.py`）

```bash
# Stage A（默认推荐）：AHB 零拷贝 + Quad-Views + SGSR v1 羽化 + Pampas Depth-PTW
python3 -B scripts/vr.py prepare --stratos-ahb --sr-mode sgsr1 --interp-mode ptw-depth

# Stage A + PICO 合成器超分 / 锐化 A/B（与 sgsr1 二选一，同一层禁止同时开启 SR 与 Sharpen）
python3 -B scripts/vr.py prepare --stratos-ahb --sr-mode pico-sr --interp-mode ptw-depth
python3 -B scripts/vr.py prepare --stratos-ahb --sr-mode pico-sharpen --interp-mode ptw-depth

# Stage B（实验）：启用 Adreno 840 VK_QCOM_image_processing2 运动矢量 + XR_FB_space_warp
python3 -B scripts/vr.py prepare --stratos-ahb --sr-mode sgsr1 --interp-mode qcom-appsw

# 一键回滚 ActiveRuntime、D: 盘映射与 d3d12core.dll
python3 -B scripts/vr.py restore
```

| 环境变量 | 取值 | 说明 |
| :--- | :--- | :--- |
| `STRATOS_XR_AHB` | `0`/`1` | 启用 `libstratos_turnip_ahb.so` 注入 4 个 Android/FD Vulkan 扩展 |
| `STRATOS_XR_SR_MODE` | `0`/`1`/`2`/`3` | `0=off`, `1=pico-sr`, `2=pico-sharpen`, `3=sgsr1` |
| `STRATOS_XR_INTERP_MODE` | `0`/`1` | `0=ptw-depth` (Stage A), `1=qcom-appsw` (Stage B) |
| `STRATOS_XR_SPACEWARP` | `0`/`1` | 仅 `qcom-appsw` 模式置 `1`，宿主按需 `dlopen("libvulkan.so")` 调度 block-match |
| `XR_RUNTIME_JSON` | `C:\stratos-xr\vr\stratos_xr.json` | 指向容器侧 `stratos_xr` OpenXR Runtime manifest |
