# StratosXR：Microsoft Flight Simulator 2024 移植 PICO Space Pro 详细架构与实施计划

> **目标平台**：PICO Space Pro（3nm 骁龙至尊空间计算处理器 + PICO Luna 空间感知协处理器 + 16GB LPDDR5X + 双目 3840×3552 Micro-OLED + PICO OS 6）  
> **目标软件**：Microsoft Flight Simulator 2024（**仅限 Steam Win32 发行版**，DirectX 12 + Native OpenXR）  
> **工程性质**：无引擎源码条件下的 **ARM64EC 动态二进制转译 + D3D12→Vulkan→AHardwareBuffer 跨驱动零拷贝桥接 + 硬件级眼动 Quad-Views 注视点渲染** 原生端侧运行时移植

---

## 目录

1. [项目定位与性能目标 (KPI)](#1-项目定位与性能目标-kpi)
2. [硬件红利与四大硬性约束](#2-硬件红利与四大硬性约束)
3. [子模块源码审计与差距分析 (Gap Analysis)](#3-子模块源码审计与差距分析-gap-analysis)
4. [端到端目标系统架构](#4-端到端目标系统架构)
5. [四大核心工程模块详细设计](#5-四大核心工程模块详细设计)
   - [5.1 模块 A：跨驱动 D3D12 → Vulkan → AHardwareBuffer 零拷贝链路](#51-模块-a跨驱动-d3d12--vulkan--ahardwarebuffer-零拷贝链路)
   - [5.2 模块 B：PICO Luna 眼动追踪与 Quad-Views 四视图注视点渲染](#52-模块-b-pico-luna-眼动追踪与-quad-views-四视图注视点渲染)
   - [5.3 模块 C：Oryon Gen3 ARMv9 指令转译与 ARM64EC 进程隔离](#53-模块-c-oryon-gen3-armv9-指令转译与-arm64ec-进程隔离)
   - [5.4 模块 D：16GB LPDDR5X 统一内存 (UMA) 防爆与系统减负](#54-模块-d16gb-lpddr5x-统一内存-uma-防爆与系统减负)
6. [四阶段实施路线图与里程碑验收标准](#6-四阶段实施路线图与里程碑验收标准)
7. [核心技术风险矩阵与降级预案](#7-核心技术风险矩阵与降级预案)

---

## 1. 项目定位与性能目标 (KPI)

在不获取微软/Asobo 闭源引擎代码的前提下，通过深度定制 `WinlatorXR (cmod_bionic)` 与 `Proton 11 (ARM64EC / wineopenxr / vkd3d-proton)`，实现 MSFS 2024 在 PICO Space Pro 外置计算盒上的**纯端侧独立运行**。

| 维度 | 目标工程指标 | 实现手段摘要 |
| :--- | :--- | :--- |
| **总内存峰值控制** | 整机占用 `≤ 14.8 GB`，游戏容器 `≤ 10.5 GB` | DXGI 4GB/5GB 显存预算硬钳制 + JavaSteam 免 CEF 启动 + PICO 独占沉浸模式 |
| **有效像素着色负载** | 从 `2730 万像素/帧` 压降至 `~585 万像素/帧`（**-78.5%**） | PICO Luna 10ms 眼动追踪直通 MSFS 2024 原生 OpenXR Quad-Views + 内置 FSR 2/3 |
| **中心视野仪表清晰度** | 注视焦点区域等效 `40~45 PPD` | Quad-Views 高清内嵌层（Foveal Inset `1440×1440`/眼）实时跟随视线 |
| **目标帧率与合成输出** | 端侧原生渲染 `36 FPS` → 屏幕输出 `72Hz`（进阶 `45→90Hz`） | 提交深度层 `XR_KHR_composition_layer_depth` 驱动 PICO Spatial Engine 异步空间插帧 (SSW) |
| **跨进程/跨驱动拷贝** | `0 次` CPU 拷贝，消除中继 `vkCmdCopyImage` | `vkd3d-proton` 直接在 `AHardwareBuffer` 背书的 `VkImage` 上创建 D3D12 Swapchain 资源 |

---

## 2. 硬件红利与四大硬性约束

### 2.1 PICO Space Pro 的三大破局红利
1. **分体式计算盒 + 主动散热风道 + 100Gbps 光纤（`<10μs` 延迟）**：主芯片（3nm 骁龙至尊空间计算处理器：第三代 Oryon ARMv9.3-A CPU + Adreno Gen8 GPU）与 7000mAh 电池位于随身计算盒中，彻底解除传统一体机头戴端 10W 发热撞温度墙的限制，允许 CPU/GPU 长时间满血释放。
2. **PICO Luna 空间感知协处理器卸载**：12 路摄像头 + dToF 的 SLAM 空间建图、手势透视及 **10ms 低延迟眼动追踪**全部由头显端 Luna 芯片独立运算，**不抢占主芯片 CPU/GPU 时间片与 LPDDR5X 内存带宽**。
3. **PICO OS 6 原生 OpenXR 1.1 与 ETFR 支持**：系统合成器原生具备高精度眼动交互与空间重投影能力。

### 2.2 四大硬性技术约束
1. **版本铁律（仅限 Steam Win32 版）**：MS Store / XGP 版采用 UWP/GDK `GamingServices` 加密虚拟文件系统（XVFS），无法在 Wine/Proton 下挂载解密；**必须使用 Steam 发行的 Win32 版本**。
2. **16GB LPDDR5X 统一内存墙（头号死穴）**：PC 端 VR 推荐 `32GB RAM + 12GB VRAM`，而在一体机上 16GB 为 CPU+GPU 共享物理内存。所幸 MSFS 2024 改为“薄客户端 + Azure 云端按需流式加载”，通过显存预算欺骗可强行约束其驻留集大小。
3. **强制 AVX2（256-bit SIMD）指令集**：MSFS 2024 地形流式解压与气动解算重度依赖 AVX2。第三代 Oryon 虽支持 **ARMv9 SVE2**，但硬件向量寄存器物理宽度为 **128-bit**（4×128-bit Vector ALU），必须依赖最新 FEXCore 的高性能 256→2×128-bit 向量拆分 JIT。
4. **容器内开源驱动与宿主闭源驱动的隔离边界**：容器内运行 `vkd3d-proton` 必须使用开源 **Mesa Turnip (Gen8)** 驱动以获得桌面级 Vulkan 扩展；而宿主 Android `:vr_process` 中的 PICO OpenXR Loader 运行在**高通官方闭源驱动**之上。两套驱动的私有 `dmabuf/opaque fd` 互不兼容，**唯有 Android `AHardwareBuffer` (`VK_ANDROID_external_memory_android_hardware_buffer`) 能无损跨越这一驱动边界**。

---

## 3. 子模块源码审计与差距分析 (Gap Analysis)

通过对本仓库挂载的两个子模块进行源码级审计，当前底座能力与缺口如下：

### 3.1 `external/WinlatorXR` (`cmod_bionic` 分支) 已有基建
* **开箱即用的预置核心资产包（位于 `app/src/main/assets/`）**：
  * `contents/proton-11.0-2-arm64ec-wxr-vr.wcp`：已预置支持 ARM64EC 与 `wxr_bridge.so` 的 Proton 11 容器运行时。
  * `fexcore/fexcore-2609.tzst`：支持 ARMv9 向量转译的 FEXCore 2609。
  * `dxwrapper/vkd3d-arm64ec-3.0.1-0.tzst`：原生 ARM64EC 编译的 `vkd3d-proton 3.0.1`。
  * `graphics_driver/adrenotools-Turnip_Gen8_V37.tzst`：针对骁龙至尊系 Adreno 8xx (Gen8) 的开源 Turnip 驱动包。
  * `libs/JavaSteam/javasteam-1.8.0.1-18-SNAPSHOT.jar` + `depotdownloader`：APK 原生集成 Steam 登录与游戏下载器，**无需在容器内运行吃掉 ~2GB 内存的桌面版 `steamwebhelper.exe` (CEF)**。
  * `app/src/main/cpp/winlator/map_merge_shim.c`：合并 Wine 64KB 细碎匿名内存映射，防止重度游戏撑爆 Android 内核 `vm.max_map_count` 上限。
* **已有的跨进程 Direct VR 通道**：
  * 容器侧 `tools/wxr_bridge/`（`wxr_bridge_pe.c` + `wxr_bridge_unix.c`）与宿主 `:vr_process` 侧 `app/src/main/cpp/xr/direct.c` 已建立基于抽象命名空间 `@winlatorxr.direct`（`AF_UNIX` `SOCK_SEQPACKET`）的 `AHardwareBuffer` + `SCM_RIGHTS` 同步 fd 传输机制。

### 3.2 `external/Proton` (`proton_11.0` 分支) 已有基建
* `wineopenxr/`（`openxr.c`、`openxr_loader.c`、`vkd3d-proton-interop.h`）：
  * 已包含 `XR_KHR_D3D12_enable` → `XR_KHR_vulkan_enable` 的扩展映射框架。
  * `vkd3d-proton-interop.h` 已定义 `ID3D12DeviceExt1::CreateResourceFromBorrowedHandle` 与 `ID3D12DXVKInteropDevice`，支持直接从外部 `VkImage` 句柄构造 `ID3D12Resource` 及提取底层 `VkQueue`。

### 3.3 阻碍 MSFS 2024 运行的四大精确代码缺口

| 编号 | 现有代码位置 | 当前实现局限 | MSFS 2024 移植必需改造 |
| :--- | :--- | :--- | :--- |
| **Gap 1** | `WinlatorXR/tools/wxr_bridge/wxr_bridge_unix.c` & `OXRWXR_v41.wcp` | 仅支持 **D3D11**（依赖 DXVK 导出的 `DxgkSharedResource` NT 句柄走 `d3dkmt_object_open`） | 增加 **D3D12 (`XR_KHR_D3D12_enable`)** 通路，对接 `vkd3d-proton` 的 `ID3D12DeviceExt1` / `ID3D12DXVKInteropDevice` |
| **Gap 2** | `wxr_bridge_unix.c` (`vkCmdCopyImage`) & `cpp/xr/direct.c` (`EGLImage`) | 存在**两次全帧 GPU 拷贝**：Turnip 内部 `src→dst(AHB)` 中继拷贝一次，宿主 GLES3 合成再采样渲染一次 | 扩展 `vkd3d-proton` 直接在 AHB 导出的 `VkImage` 上借用建纹理（**砍掉容器内中继拷贝**）；宿主侧直绑 OpenXR Swapchain 或外部纹理直通 |
| **Gap 3** | `cpp/xr/direct.h` (`WXR_DIRECT_MAX_VIEWS 2`) & `cpp/xr/engine.c` | 硬编码最多 **2 个视图**，且 `engine.c` 未开启眼动扩展、Quad-Views 扩展及深度重投影层 | 扩展为 **4 视图 (`MAX_VIEWS = 4`)**，在 `engine.c` 开启 `XR_EXT_eye_gaze_interaction` 回传 Luna 眼动位姿，激活 MSFS 2024 原生 Quad-Views |
| **Gap 4** | `app/src/main/AndroidManifest.xml` (`com.winlator.xr.runtime.Pico`) | `targetSdkVersion 28`，仅声明基础 `pvr.app.type=vr`，缺 PICO OS 6 眼动权限与独占空间模式 | 补齐 PICO OS 6 眼动追踪权限、独占沉浸空间 Metadata（挂起 Shared Space 释放内存）与高刷/性能线程提示 |

---

## 4. 端到端目标系统架构

```mermaid
flowchart TD
    subgraph Container["Wine / Proton 11 ARM64EC 容器进程 (Android Bionic 原生宿主)"]
        MSFS["FlightSimulator2024.exe (x86_64)<br/>DirectX 12 + Native OpenXR Quad-Views + FSR 2/3"]
        FEX["FEXCore 2609+ JIT<br/>(ARMv9 128-bit SVE2 加速 AVX2 / TSO 放松)"]
        NET["原生 ARM64 GnuTLS / WinHTTP<br/>(Azure 全球地形流式加载)"]
        VKD3D["vkd3d-proton 3.0+ (ARM64EC)<br/>dxgi.maxDeviceMemory=4096MB 钳制<br/>+ VK_ANDROID_external_memory_ahb"]
        OXR_CLIENT["StratosXR OpenXR Client / wineopenxr<br/>(XR_KHR_D3D12_enable + XR_VARJO_quad_views)"]
        TURNIP["AdrenoTools: Mesa Turnip Gen8 驱动<br/>(直接向 AHardwareBuffer 渲染 4 路视图)"]

        MSFS -->|"x86_64 指令"| FEX
        MSFS -->|"HTTPS 流式请求"| NET
        MSFS -->|"D3D12 渲染指令"| VKD3D
        MSFS -->|"Win32 OpenXR 调用"| OXR_CLIENT
        OXR_CLIENT <-->|"ID3D12DeviceExt1 借用 VkImage<br/>& 队列同步"| VKD3D
        VKD3D --> TURNIP
    end

    subgraph IPC["跨进程零拷贝通道 (@winlatorxr.direct + ashmem)"]
        AHB["4x AHardwareBuffer 句柄 (初始化时一次性传递)<br/>+ 每帧 Sync FD (SCM_RIGHTS)"]
        GAZE_SHM["ashmem 无锁共享内存页<br/>(10ms Luna 眼动视线射线 + 头显 6DoF 位姿 + 帧时序)"]
    end

    subgraph HostVR["WinlatorXR :vr_process 宿主进程 (com.winlator.xr.runtime.Pico)"]
        DIRECT_RX["cpp/xr/direct.c (升级 4-View Quad-Views 接收器)"]
        ENGINE["cpp/xr/engine.c (PICO OS 6 OpenXR 1.1)<br/>XR_EXT_eye_gaze_interaction + Depth Layer"]
        PICO_RT["PICO Spatial Engine 系统合成器<br/>(四视图合成 + 36->72Hz SSW 异步空间插帧)"]
    end

    subgraph Hardware["PICO Space Pro 分体式双芯硬件"]
        PUCK["随身计算盒 (100Gbps 光纤)<br/>3nm 骁龙至尊处理器 (Oryon Gen3 + Adreno Gen8)<br/>16GB LPDDR5X UMA + UFS 4.0"]
        LUNA["头显端 (264g): PICO Luna 协处理器<br/>13 路传感器 SLAM + 10ms 硬件眼动追踪<br/>双 3840x3552 Micro-OLED (45.82 PPD)"]
    end

    TURNIP ==>|"零拷贝直写物理内存"| AHB
    AHB ==> DIRECT_RX
    GAZE_SHM -.->|"零系统调用读取"| OXR_CLIENT
    ENGINE -.->|"写入实时 Gaze Vector"| GAZE_SHM
    DIRECT_RX --> ENGINE
    ENGINE --> PICO_RT
    PICO_RT --> PUCK
    LUNA <-->|"100Gbps 聚合光纤 (<10us)"| PUCK
```

---

## 5. 四大核心工程模块详细设计

### 5.1 模块 A：跨驱动 D3D12 → Vulkan → AHardwareBuffer 零拷贝链路

为了跨越容器内 **Turnip Gen8** 与宿主侧 **PICO 官方驱动** 的隔离，同时消灭 `wxr_bridge_unix.c` 现有的 `vkCmdCopyImage` 全帧拷贝，采用 **“源头 AHB 分配 + `vkd3d-proton` 句柄借用”** 方案：

1. **在 `vkd3d-proton` 中开启 Android 外部硬件缓冲扩展**：
   * 通过 `./scripts/sync-submodules.sh --with-vkd3d` 浅拉取 `external/Proton/vkd3d-proton`。
   * 在 `vkd3d-proton` 创建 `VkDevice` 时，检测并注入扩展：
     * `VK_ANDROID_external_memory_android_hardware_buffer`
     * `VK_EXT_queue_family_foreign`
     * `VK_KHR_external_semaphore_fd`
2. **零拷贝 Swapchain 资源创建（`xrCreateSwapchain`）**：
   * 当 MSFS 2024 请求创建 4 视图（或双目 Array）Swapchain 时，容器内桥接层直接调用 Android NDK `AHardwareBuffer_allocate()`（Usage 设为 `AHARDWAREBUFFER_USAGE_GPU_FRAMEBUFFER | AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE`，格式 `R8G8B8A8_UNORM` / sRGB 视图兼容）。
   * 在 `vkd3d-proton` 所在的**同一个 `VkDevice`** 上，通过 `VkImportAndroidHardwareBufferInfoANDROID` 将该 `AHardwareBuffer` 导入为 `VkImage`（无需创建第二个中继 `VkDevice`！）。
   * 调用 `vkd3d-proton-interop.h` 中现成的 `ID3D12DeviceExt1::CreateResourceFromBorrowedHandle(desc, vk_image_handle, &d3d12_resource)`，将其包装为 `ID3D12Resource` 返回给 MSFS 2024 的 `xrEnumerateSwapchainImages`。
   * 通过 `AHardwareBuffer_sendHandleToUnixSocket` 将缓冲句柄一次性注册给宿主 `:vr_process` 的 `direct.c`。
3. **每帧同步（`xrReleaseSwapchainImage` / `xrEndFrame`）**：
   * 通过 `ID3D12DXVKInteropDevice::GetVulkanQueueInfo` 获取 MSFS 2024 的 D3D12 主渲染队列对应的 `VkQueue`，提交一个导出 `VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_SYNC_FD_BIT` 的信号量，将该 `sync_fd` 随 `WXR_DIRECT_FRAME` 发给宿主侧 OpenXR 渲染线程等待消费。
   * **收益**：彻底砍掉 `wxr_bridge_unix.c` 中每帧双目纹理拷贝的带宽与 ~2.5ms GPU 耗时。

---

### 5.2 模块 B：PICO Luna 眼动追踪与 Quad-Views 四视图注视点渲染

双目原生 `3840 × 3552 × 2 = 27,279,360` 像素在移动端绝对不可行。利用 MSFS 2024 **原生内置的 Quad-Views 注视点渲染**（无需第三方 OpenXR Toolkit 注入）：

#### 1. 四视图分辨率与像素削减预算表

| 视图层 | 单眼渲染分辨率 | 视野覆盖 (FOV) | 双眼合计像素 | 作用与等效清晰度 |
| :--- | :--- | :--- | :--- | :--- |
| **外围上下文层 (Peripheral Stereo)** | `960 × 888` | 全视场 (~105°) | `1,704,960` | 提供机舱外余光云层与速度感，消除隧道视野 |
| **眼动焦点内嵌层 (Foveal Inset)** | `1440 × 1440` | 注视中心 (~32°~36°) | `4,147,200` | 动态追踪眼球落点，座舱 PFD/MFD 航电字迹达 **~42-45 PPD** |
| **四视图总计 (Quad-Views Total)** | — | — | **`5,852,160`** | **相比原生双目 2728 万像素降低 78.5% 着色压力** |

*(配合游戏内开启 **AMD FSR 2/3 Quality [67% 内部缩放]**，实际重度延迟着色像素进一步压降至 **~260 万像素/帧**，完全落入 3nm Adreno Gen8 的 36~45 FPS 甜点区间！)*

#### 2. 代码改造清单
* **宿主侧 `external/WinlatorXR/app/src/main/cpp/xr/engine.c`**：
  * 将 `app_info.apiVersion` 从 `XR_API_VERSION_1_0` 升级至 `XR_API_VERSION_1_1`。
  * 枚举并启用 `XR_EXT_eye_gaze_interaction` 与 `XR_KHR_composition_layer_depth`。
  * 创建眼动 Action 与 `XrSpace gazeSpace`，在每帧 `xrWaitFrame` 后调用 `xrLocateSpace(gazeSpace, headSpace, predictedDisplayTime, &gazeLocation)` 获取 PICO Luna 芯片输出的低延迟注视射线，写入 `ashmem` 共享内存页。
* **协议与合成侧 `direct.h` / `direct.c`**：
  * 将 `WXR_DIRECT_MAX_VIEWS` 从 `2` 提升至 `4`（并可选增加 `depth_slot` 传递深度缓冲）。
  * 在 `direct.c` 合成提交时，将 2 路外围视图与 2 路焦点内嵌视图（带平滑边缘羽化 `edgeglow` 混合或双层 `XrCompositionLayerProjection` 叠加）一并提交给 `xrEndFrame`。
* **容器内 OpenXR 运行时侧**：
  * 向上对 MSFS 2024 暴露 `XR_VARJO_quad_views` 与 `XR_EXT_eye_gaze_interaction` 扩展。
  * 当 MSFS 2024 查询 `XR_VIEW_CONFIGURATION_TYPE_PRIMARY_QUAD_VARJO` 时，从 `ashmem` 读取最新眼动四元数，动态偏移第 3、第 4 个内嵌视图的非对称投影视锥体（Asymmetric `XrFovf`）。

---

### 5.3 模块 C：Oryon Gen3 ARMv9 指令转译与 ARM64EC 进程隔离

1. **严格维持 ARM64EC 边界**：
   * 基于 `proton-11.0-2-arm64ec-wxr-vr.wcp` 构建容器，确保只有 `FlightSimulator2024.exe` 及其随附的少量第三方 x86_64 DLL 经过 FEXCore JIT。
   * 以下高负载子系统 **100% 运行在原生 `aarch64` 指令集**：
     * `ntdll.so` / `win32u.so` 系统调用与窗口消息分发
     * `vkd3d-proton` 的多线程 D3D12 CommandList → Vulkan CommandBuffer 录制（MSFS 2024 是典型的重度多线程渲染绑定游戏，原生 ARM64EC 版 `vkd3d-proton` 相比 Box64 转译可降低 40%+ 渲染线程 CPU 瓶颈）
     * `winhttp` / `ws2_32` / `gnutls`（承载 MSFS 2024 持续不断的 Azure 全球卫星地景与气象数据 TLS 解密）
2. **FEXCore 针对第三代 Oryon 调优（`configs/fex-oryon-gen3.json`）**：
   * 确认升级至支持完整 ARMv9 **128-bit SVE2** 代码生成的 FEXCore（2609 或更新构建），优化 256-bit AVX2 FMA/Permute 指令拆分延迟。
   * 开启 `VectorTSOEnabled: false`、`MemcpySetTSOEnabled: false`、`HalfBarrierTSOEnabled: true` 以及持久化对象编译缓存（`CacheObjectCodeCompilation: true`）。
   * 利用 `XR_KHR_android_thread_settings` 将 MSFS 2024 主线程（MainThread）与渲染提交线程标记为 `XR_ANDROID_THREAD_TYPE_APPLICATION_MAIN_KHR` / `RENDERER_MAIN_KHR`，交由 PICO OS 6 调度器锁定在第三代 Oryon 超大核上。

---

### 5.4 模块 D：16GB LPDDR5X 统一内存 (UMA) 防爆与系统减负

#### 1. 16GB 物理内存硬性配额规划

| 内存消费者 | 分配上限预算 | 管控手段 |
| :--- | :--- | :--- |
| PICO OS 6 内核 + PICO Spatial Engine 合成器 | `~2.4 GB` | 启用独占沉浸式 OpenXR 模式，挂起 Shared Space 多窗口环境与豆包/Seedance 后台驻留模型 |
| WinlatorXR `:vr_process` + 4 路 Quad-Views AHB 交换链 | `~0.8 GB` | 零拷贝共享物理内存 + 禁用冗余 X11 预览桌面缓冲 |
| Proton 11 ARM64EC 运行时 + FEX JIT 代码缓存 + Turnip 驱动 | `~1.3 GB` | Bionic 原生直跑（无 Proot/VM 开销）+ `map_merge_shim.so` 压缩 VMA 数量 |
| Steam 鉴权层 | `~0.1 GB` | 用 APK 内置 `JavaSteam` 下载部署；容器内使用轻量 Steam Stub / `-silent -nochatui -nofriendsui -cef-disable-gpu` 极简模式，严禁常驻完整 CEF |
| **MSFS 2024 进程可用总池（CPU 堆 + DX12 显存合计）** | **`~10.2 GB`** | `configs/msfs2024-uma.dxvk.conf` 硬钳制 `maxDeviceMemory=4096` / `maxSharedMemory=5120` |
| **安全水位余量（防 Android `lmkd` 杀进程缓冲）** | **`~1.2 GB`** | 配合系统 ZRAM（LZ4）吸收地形切换瞬时毛刺 |
| **整机物理内存总计** | **`16.0 GB`** | — |

#### 2. MSFS 2024 端侧黄金图形预设（`UserCfg.opt` 预置模板）
* **AntiAliasing**: `FSR 2` / `FSR 3`（Mode: `Quality` 或 `Balanced`）
* **Foveated Rendering**: `ON`（Quad-Views 动态眼动）
* **Photogrammetry（摄影测量 3D 城市）**: **`OFF`**（必关项：摄影测量网格极其消耗 CPU AVX2 解压算力与数 GB 突发内存，而标准程序化建筑+卫星贴图在云端流式下内存极省且帧率极稳）
* **Terrain Level of Detail (TLOD)**: `35 ~ 50`（起降阶段 35，巡航可动态放宽至 50~65）
* **Objects Level of Detail (OLOD)**: `40`
* **Texture Resolution**: `Low`（确保全部贴图池严格收敛在 4GB DXGI 预算内）
* **Rolling Cache**: `16 GB ~ 32 GB`（指向计算盒内部 UFS 4.0 高速存储路径）

---

## 6. 四阶段实施路线图与里程碑验收标准

### Phase 1：2D 虚拟巨幕基线打通（预计第 1~2 周）
* **2026-12-21 实测**见 [Phase 1 真机记录](PHASE1.md)。Steam build 27142086 的本地客户端为 10.63 GB。PICO OS 6.3.3 报告眼动和深度扩展可用，未报告 `XR_VARJO_quad_views`。后续容器端四视图与宿主合成必须区分，不能依赖头显原生接收四视图。Steam 已启动游戏，使用者确认可用 PICO 手柄操作 Xbox Network 关联页。当前尚未完成自由飞行验收。
* **核心任务**：
  1. 编译 `external/WinlatorXR` (`cmod_bionic`) 生成基础 APK 安装至 PICO Space Pro。
  2. 通过内置 `JavaSteam`（或 PC 端下载后 `adb push`）部署 Steam 版 MSFS 2024 薄客户端（约 30~50GB）。
  3. 创建基于 `proton-11.0-2-arm64ec-wxr-vr.wcp` + `fexcore-2609` + `vkd3d-arm64ec-3.0.1` + `Turnip_Gen8_V37` 的容器，注入 `configs/msfs2024-uma.dxvk.conf` 与 `configs/fex-oryon-gen3.json`。
  4. 打通首次启动的 **Xbox Live / Microsoft Account 登录鉴权** 与 Azure 云端流式数据包拉取。
* **里程碑验收标准 (Exit Criteria)**：
  * 在头显 2D 虚拟屏幕（`1280×720` 或 `1920×1080`）下成功进入自由飞行座舱，连续飞行 30 分钟不触发 16GB OOM 闪退，整机 `dumpsys meminfo` 稳定在 `14.5 GB` 以内，2D 帧率达到 `30+ FPS`。

### Phase 2：D3D12 → `vkd3d-proton` → `AHardwareBuffer` 双目 VR 零拷贝闭环（预计第 3~5 周）

* 2026-12-21 的[双眼基线](PHASE2.md)已在头显验证游戏的立体画面和头部追踪，使用 WinlatorXR 预览复制。性能见 [Perfetto 报告](../perfetto_analysis_report.md)。
* **2026-12-24 落地更新**：已完成 `vkd3d-proton` `VK_ANDROID_external_memory_android_hardware_buffer` 扩展注入与 `bridge/stratos_xr_{pe,unix}.c` Direct v3 零拷贝 `AHardwareBuffer` + `SYNC_FD` 闭环，宿主 `direct.c` 已解除 `g_lock` 阻塞并支持 3-ring AHB 缓冲（见 [Direct 实测记录](DIRECT_PICO.md)）。

### Phase 3：PICO Luna 眼动 Quad-Views 四视图与飞行外设适配（预计第 6~7 周）
* **2026-12-24 落地更新**：宿主 `patches/winlatorxr/pico-quad-sr-depth.patch` 已支持 `MAX_VIEWS = 4` 双投影层羽化合成与 `ashmem` 眼动共享；容器侧 `stratos_xr` 已同时暴露 `XR_VARJO_quad_views` 与完整 `XR_EXT_eye_gaze_interaction` Action + `ActionSpace`（含非零 `XrEyeGazeSampleTimeEXT`），`hello_xr -g D3D12` 四视图真机实测 `73.98 FPS`（`P50 13.46 ms`，`P95 14.35 ms`）。
* **核心任务**：
  1. 更新 `AndroidManifest.xml` 中 `com.winlator.xr.runtime.Pico` 的 PICO OS 6 眼动权限与独占沉浸模式声明。
  2. 改造 `cpp/xr/engine.c`、`direct.h`、`direct.c`，支持 `MAX_VIEWS = 4`、`XR_EXT_eye_gaze_interaction` 眼动位姿 `ashmem` 共享回传，以及四视图合成提交。
  3. 在容器侧 OpenXR 运行时暴露 `XR_VARJO_quad_views`，开启 MSFS 2024 内置注视点渲染。
  4. 配置 PICO 双手控制器虚拟摇杆映射，并验证计算盒 USB-C 扩展坞直插物理飞行摇杆（HOTAS / Xbox 手柄通过 `evshim` / `SDL2` 透传）。
* **里程碑验收标准 (Exit Criteria)**：
  * 眼球转动时，注视焦点内嵌区（`1440×1440`）无感跟随（端到端感知延迟 `< 25ms`），座舱仪表文字清晰可读，GPU 着色负载相比全分辨率双目下降 `>70%`。

### Phase 4：着色器预编译缓存、深度层 SSW 插帧与动态 LOD 稳帧（预计第 8 周+）
* **2026-12-24 落地更新**：宿主已接入 OpenXR GLES 深度交换链（`XrCompositionLayerDepthInfoKHR`）与 `XR_FB_composition_layer_settings` / SGSR v1 超分（见 [超分与插帧调研](PICO_QUALCOMM_SR_INTERP.md)），容器侧已通过 `probe_depth_ahb_caps()` 完成 Adreno 840 Gralloc + Turnip Gen8 V37 深度 AHB 格式探测（`caps=0xe`），并在 `--quad-xr` 构建中默认启用 `STRATOS_EXCLUSIVE_PRIME=1` 动态渲染/主线程绑核与 2D 镜像窗口休眠（`--sleep-2d-mirror`）。
* **核心任务**：
  1. 通过 `VKD3D_SHADER_CACHE_PATH` 将 `vkd3d-proton` 的管线缓存保存在容器私有目录，比较冷启动和再次载入同一场景。当前版本的 `pipeline_library_app_cache` 会关闭内部缓存，只依赖游戏自己的缓存。
  2. 打通 `XR_KHR_composition_layer_depth` 深度缓冲提交，锁定游戏引擎帧率上限为 `36 FPS`（72Hz 模式）或 `45 FPS`（90Hz 模式），激活 PICO Spatial Engine 硬件 SSW 空间插帧。
  3. （进阶可选）在容器内集成轻量级动态内存/帧率守护进程（基于 SimConnect 实时监测可用物理内存与帧耗时，自动在起降繁忙机场将 TLOD 下调至 `25`，高空巡航自动回升至 `65`）。
* **里程碑验收标准 (Exit Criteria)**：
  * 完成一次完整的“起飞 → 爬升巡航 → 进近降落” 45 分钟航线 VR 飞行，全程无 OOM、无严重着色器卡顿，头显合成器稳定输出 `72Hz` 顺滑画面。

---

## 7. 核心技术风险矩阵与降级预案

| 风险项 | 触发概率 | 现象与根因 | 工程应对与降级预案 |
| :--- | :--- | :--- | :--- |
| **Adreno Gen8 驱动兼容性 Bug** | 高 | MSFS 2024 复杂大气散射/地形 Compute Shader 在 `Turnip_Gen8_V37` 下出现贴图闪烁或 GMEM Page Fault | 1. 持续跟进 `whitebelyash/mesa-unified (turnip/gen8)` 最新构建；<br/>2. 通过 `TU_DEBUG` 或 `VKD3D_CONFIG` 对特定出错 PSO 降级规避；<br/>3. 测试 `adrenotools` 包装高通官方 `v863+` 驱动作为对照备份。 |
| **Xbox Network 登录页无法显示** | 高 | 首次登录依赖 Steam 内嵌网页。轻量容器实测停在关联页，独立测试容器使用官方 Steam CEF 后已完成认证并到达游戏主菜单。 | 由用户在头显的官方页面登录，保留各端独立的账号会话。评估轻量容器对 Steam HTML Surface 的支持和网页进程内存开销。详见[真机记录](PHASE1.md#xbox-登录排查)。 |
| **超大型枢纽机场内存尖峰 (>16GB)** | 高 | 在希思罗 (EGLL) / 肯尼迪 (KJFK) 等复杂机场 + 实时交通全开时瞬间突破 16GB 被 `lmkd` 强杀 | 1. 关闭 AI 实时空中交通与机场地面杂项车辆；<br/>2. 进一步将 `dxgi.maxDeviceMemory` 下调至 `3584MB`；<br/>3. 部署 SimConnect 动态 TLOD 内存水位保护脚本。 |
| **纯端侧性能上限无法满足极致画质场景** | 中 | 当用户希望开启全高画质 + 摄影测量城市 + 满血双目 4K 时，移动端 SoC 物理算力见顶 | **保留端云/局域网混合模式（Plan B）**：同一台 PICO Space Pro 在户外/差旅时用 `StratosXR` 纯端侧独立飞行；居家/有高配主机时切换 `WiVRn / Virtual Desktop VDXR` 走 Luna 眼动注视点串流，满血跑满双目 `3840×3552` 45.82 PPD。 |
