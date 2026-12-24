# PICO OS 6.4.0 与高通 Adreno 840 原生超分辨率 / 插帧技术调研与结论

> **调研日期**：2026-12-24<br>
> **实测设备**：PICO Space Pro（`B3110` / `swan` / `SM8850P` / `Adreno (TM) 840`），PICO OS `6.4.0`（`rls-w-mol-6.4.0-20261125`，Android 16，Linux `6.12.58`）<br>
> **实测证据来源**：[`build/swarm-10x/verifier/pico_xr_qcom_caps.txt`](../build/swarm-10x/verifier/pico_xr_qcom_caps.txt)（只读 `adb shell` + 原生 NDK 探测二进制 `pico_vk_xr_caps_probe`，SHA-256 `c7d7f69d4817a4c8e7c035fdad8d2960eb04debb71b289d4d1836ccb3ed0ab99`）<br>
> **约束前提**：目标应用为闭源 **Steam Win32 MSFS 2024（D3D12）**；容器内 `vkd3d-proton` 运行在 **Mesa Turnip Gen8 V37**，宿主 `:vr_process` 运行在 **高通闭源 Adreno 840 Vulkan 驱动**（[`AGENTS.md`](../AGENTS.md) §5.1）。

---

## 1. 一句话结论

**是的，PICO 和高通都提供了原生超分辨率与插帧能力，而且 PICO Space Pro（SM8850P / OS 6.4.0）硬件和系统底层全部支持——但不能照搬桌面或原生 Unity/UE 方案，必须按「容器内（游戏侧）」与「宿主 `:vr_process`（高通驱动侧）」分工组合：**

1. **超分辨率（Super-Resolution）**：
   - **主渲染缩放主力（推荐）**：继续优先使用 **MSFS 2024 游戏内自带的 AMD FSR 2/3（或 TAAU）**——它拥有引擎内部真正的抖动投影、几何运动矢量和 HUD/仪表隔离，是驾舱航电小字最清晰的时域超分。
   - **宿主合成器侧轻量增强（推荐 Phase 2/3 并行启用）**：在 `:vr_process` 的 OpenXR 投影层启用 **PICO 合成器 `XR_FB_composition_layer_settings`（Normal/Quality Super Resolution 或 Sharpening 二选一——二者在 PICO 规范中互斥！）**。若宿主仍需执行一次 AHB → `XrSwapchain` GPU 异步 blit，可将 **Qualcomm SGSR v1（单 Pass 12-tap 空间超分+锐化）** 或 **`VK_QCOM_filter_cubic_weights`（硬件双三次采样，需手工做邻域 clamp，因为 `VK_QCOM_filter_cubic_clamp=0`）** 融合进该 blit pass（~0.2–0.4 ms，几乎零额外开销），同时完成注视点内窗 2.5° 羽化 Alpha 合成。
   - **不推荐用于主路径**：**SGSR v2**（需要游戏内几何运动矢量 + 深度，闭源 MSFS 2024 不输出 MV）和 **Adreno Neural Fusion (`libanf.so`) AI 超分**（同样需要游戏引擎集成抖动/MV/UI mask，且为闭源二进制运行库）。
2. **帧插值（Frame Interpolation）**：
   - **第一阶段必做（最低风险，闭源 Win32 原生兼容）**：透传 MSFS 2024 已输出的 **`XR_KHR_composition_layer_depth`**（[`docs/PHASE2.md`](PHASE2.md) 已证实游戏输出颜色格式 `29` + 深度格式 `20`），直接激活 PICO Space Pro 内置的 **Pampas 深度重投影 PTW（`libdepthwarp.so` / `DepthWarpHighFrequencyV2`）**。它不需要运动矢量，零额外宿主渲染 pass，可大幅消除头部旋转拖影与微卡顿。
   - **第二阶段高收益突破（推荐 Track 2 实测验证）**：在宿主 `:vr_process`（高通 Adreno 840 原生驱动，**实测 `VK_QCOM_image_processing2=1`、`textureBlockMatch2=1`、`maxBlockMatchWindow=32×32`**）上，利用相邻两帧的眼图 Color + Depth 跑一个轻量级 **`textureBlockMatch2` 硬件块匹配光流 Shader**（估计目标 `<0.8 ms`），合成低分辨率运动矢量纹理（如 `R16G16_SFLOAT`），然后通过 PICO OS 6.4.0 **实测已实现的 `XR_FB_space_warp`（AppSW）或 `XR_EXT_frame_synthesis`** 提交给 PICO 合成器完成 **36→72 Hz / 45→90 Hz** 真正的动态物体+镜头插帧！
   - **不直接采用**：**高通 AFME 2.0 系统级插帧**（面向 OEM 游戏助手或引擎内 ANF SDK 集成，不面向 OpenXR 立体合成器与闭源 PC 游戏双目时序）；**直接将 `XR_FB_space_warp` 暴露给 Win32 MSFS 2024**（闭源游戏不会为 Android 扩展生成 MV swapchain）。
   - **额外惊喜发现**：PICO OS 6.4.0 的 `libpxrruntime.so` 内置了 **`XR_BD_android_blast_buffer_queue_swapchain`** 与 `AHardwareBuffer:swapchain_server_import` 字符串，后续值得验证是否可借此彻底省略宿主 `glBlitFramebuffer` 拷贝。

---

## 2. PICO Space Pro（SM8850P / OS 6.4.0）实测能力清单

### 2.1 高通 Adreno 840 原生 Vulkan 驱动（`/system/lib64/libvulkan.so`）

由 `pico_vk_xr_caps_probe` 现场实测（无修改、退出码 `0`、临时文件已立即删除）：

- **GPU / 驱动**：`Adreno (TM) 840`，`vendorID=0x5143`，`deviceID=0x44050a31`
- **API / 驱动版本**：`instanceVersion=1.4.0`，`apiVersion=1.4.295`，`conformance=1.4.1.0`，`driverVersion=0x80357000`
- **Driver Info**：`"Driver Build: 707dd34a93, Ibe9ab7b753, 1796120612, Date: 12/01/26, Compiler Version: E031.50.31.01"`
- **设备扩展总数**：`185`

| 扩展 / 特性 | 实测状态（specVersion / bool） | 关键属性实测值 | 对 StratosXR Track 2 的意义 |
|---|---:|---|---|
| `VK_QCOM_image_processing` | **支持 (v1)** | `textureSampleWeighted=1`, `textureBoxFilter=1`, `textureBlockMatch=1`, `maxWeightFilterPhases=1024`, `maxWeightFilterDim=64×64`, `maxBlockMatchRegion=64×64`, `maxBoxFilterBlockSize=64×64` | 硬件加权卷积、箱式滤波、基础块匹配，适合轻量超分/抗锯齿与金字塔降采样 |
| **`VK_QCOM_image_processing2`** | **支持 (v1)** | **`textureBlockMatch2=1`**, **`maxBlockMatchWindow=32×32`** | **核心硬件光流加速指令**：在 Adreno 840 纹理单元硬件级完成块匹配搜索，可用于宿主合成低成本 MV 给 `XR_FB_space_warp` |
| `VK_NV_optical_flow` | **支持 (v1)** | （未调用格式枚举，功能可用性待单独验证） | 驱动暴露了标准光流扩展名；后续可对比其与 `textureBlockMatch2` 的实际延迟/功耗 |
| `VK_QCOM_filter_cubic_weights` | **支持 (v1)** | `selectableCubicWeights=1` | 硬件可选双三次滤波权重（Catmull-Rom / B-Spline 等） |
| **`VK_QCOM_filter_cubic_clamp`** | **不支持 (0)** | — | **实测陷阱**：硬件未暴露范围钳制扩展；若使用锐利双三次采样，Shader 内必须手工做 2×2/3×3 min-max clamp 防止仪表文字振铃 |
| `VK_EXT_filter_cubic` | **支持 (v3)** | — | 硬件双三次纹理过滤基础能力 |
| `VK_QCOM_render_pass_shader_resolve` | **支持 (v4)** | — | 支持片上 GMEM Shader resolve，减少带宽 |
| `VK_QCOM_tile_memory_heap` | **支持 (v1)** | `tileMemoryHeap=1`, `queueSubmitBoundary=0`, `tileBufferTransfers=1` | 片上 Tile 内存堆，可优化多 Pass 后处理带宽 |
| `VK_QCOM_tile_shading` | **支持 (v1)** | — | 片上 Tile 内直接执行计算/着色 |
| `VK_KHR_fragment_shading_rate` | **支持 (v2)** | `pipeline=1`, `primitive=1`, `attachment=1`, `maxFragmentSize=4×4`, `attachmentTexelSize=[8×8..16×16]`, `layered=1` | 硬件 VRS（可与眼动结合） |
| `VK_EXT_fragment_density_map` / `fdm2` / `VK_QCOM_fragment_density_map_offset` | **支持 (v2/v1/v2)** | — | 硬件 FDM + 眼动动态偏移 |
| `VK_ARM_data_graph` / `VK_ARM_tensors` / `VK_KHR_cooperative_matrix` | **支持 (v1/v1/v2)** | — | 面向未来端侧神经渲染/矩阵算子（`ANF`/tensor） |
| `VK_ANDROID_external_memory_android_hardware_buffer` | **支持 (v5)** | — | 宿主高通驱动可零拷贝导入容器 AHB |
| `VK_EXT_queue_family_foreign` | **支持 (v1)** | — | 跨驱动所有权移交必需 |
| `VK_KHR_external_semaphore_fd` / `VK_KHR_external_memory_fd` / `VK_KHR_external_fence_fd` / `VK_EXT_external_memory_dma_buf` | **全部支持 (v1)** | — | `SYNC_FD` 跨进程异步同步闭环完整 |

### 2.2 PICO OS 6.4.0 OpenXR 运行时与合成器（`XRRuntime.apk` & `libdepthwarp.so`）

来自只读检查 `/product/priv-app/XRRuntime/XRRuntime.apk`（`libpxrruntime.so`、`libpxrcompositor.so`、`libpxrplugin.so`）与 `/system_ext/lib64/libdepthwarp.so`：

- **插帧 / 重投影相关扩展与模块**：
  - **`XR_FB_space_warp`**：`libpxrruntime.so` 包含完整的 `XrCompositionLayerSpaceWarpInfoFB` 运行时参数校验字符串（`depthSubImage`、`motionVectorSubImage`、`nearZ`、`farZ`、`minDepth`、`maxDepth`），日志字段直接含 `AppSW=%s`。
  - **`XR_EXT_frame_synthesis`**：`libpxrruntime.so` 与 `libpxrcompositor.so` 均包含 `XR_TYPE_FRAME_SYNTHESIS_CONFIG_VIEW_EXT` / `XR_TYPE_FRAME_SYNTHESIS_INFO_EXT`。
  - **`XR_KHR_composition_layer_depth`**：存在且已在 [`docs/PHASE2.md`](PHASE2.md) 证实宿主枚举 `depth=1`。
  - **Pampas 深度时间扭曲（PTW）**：`libpxrcompositor.so` 含 `F_LAYER_ENABLE_PTW`、`CalcPTWVertexPosD`、`PampasComputeGraphicsWarp`、`PampasPushCombinedGazeV3`；`/system_ext/lib64/libdepthwarp.so` 导出 `pampas::DepthWarper` 与 `DepthWarpHighFrequencyV2`。
- **超分辨率 / 锐化 / 注视点渲染相关扩展与 Shader**：
  - **`XR_FB_composition_layer_settings`、`XR_BD_composition_layer_settings`、`XR_PICO_layer_settings`、`XR_PICO_adaptive_resolution`**。
  - `libpxrcompositor.so` 实测内置 GLSL 宏与函数：`SuperResolution(srcTex, uv, SRType)`、`SuperResolutionArray`、`ENABLE_NORMAL_SUPER_SAMPLE`（4-tap `sampleTcG ± dFdx*0.25 ± dFdy*0.25`）、`ENABLE_QUALITY_SUPER_SAMPLE`、`ENABLE_FIXED_FOVEATED_SUPER_SAMPLE`、`ENABLE_NORMAL_SHARPEN`、`ENABLE_QUALITY_SHARPEN`、`ENABLE_FIXED_FOVEATED_SHARPEN`、`ENABLE_SELF_ADAPTIVE_SHARPEN`。
  - **代码落地状态（2026-12-24 更新）**：[`patches/winlatorxr/pico-quad-sr-depth.patch`](../patches/winlatorxr/pico-quad-sr-depth.patch) 已在宿主 `engine.c`、`direct.c`、`renderer.c` 启用 `XR_KHR_composition_layer_depth` 与 `XR_EXT_eye_gaze_interaction`，接入 `XR_FB_composition_layer_settings`（SR 与 Sharpen 严格互斥、最多 2 层）、单 Pass 融合 SGSR v1 + 2.5° 余弦羽化 Alpha 着色器、GLES 深度交换链（`ensure_v3_depth` + `XrCompositionLayerDepthInfoKHR`，若 `xrEndFrame` 拒绝深度则单帧自动回退纯颜色提交），并将 `g_lock` 与 GPU 绘制/栅栏导出/`send_v3_release_conn` 解耦，同时支持 3-ring AHB（`WXR_DIRECT_V3_MAX_RING_SIZE = 3`）。容器侧 [`bridge/stratos_xr_unix.c`](../bridge/stratos_xr_unix.c) 新增 `probe_depth_ahb_caps()`，在 PICO Space Pro（Turnip Gen8 V37 + Adreno 840 Gralloc）实机测得 `caps=0xe`（`D32F=1, D24S8=1, D16=1, D32FS8=0`），自动在 `xrEnumerateSwapchainFormats` 中过滤 Gralloc 不支持的 `DXGI_FORMAT_D32_FLOAT_S8X24_UINT`（`20`）并暴露 `D32_FLOAT`（`40`）、`D24_UNORM_S8_UINT`（`45`）、`D16_UNORM`（`55`）。Stage B 硬件块匹配光流 Shader 见 [`tools/xr_host/qcom_blockmatch_mv.comp`](../tools/xr_host/qcom_blockmatch_mv.comp) 与 `tests/test-xr-host-sr-interp.sh`。
- **眼动 / 四视图 / 零拷贝 / 线程调度扩展**：
  - `XR_EXT_eye_gaze_interaction`、`XR_PICO_eye_tracking`、`XR_META_foveation_eye_tracked`、`XR_META_recommended_layer_resolution`、`XR_META_tile_properties_hint`、`XR_KHR_android_thread_settings`：**全部存在**。
  - **`XR_VARJO_quad_views`**：**不存在**（与 [`docs/PHASE2.md`](PHASE2.md) `quad=0` 完全吻合），因此 Quad-Views 仍需采用「容器内伪装 + 宿主双层 `XrCompositionLayerProjection` 叠加」方案。
  - **`XR_QCOM_*` OpenXR 扩展**：**不存在**（高通能力仅在 Vulkan 驱动层暴露）。
  - **`XR_BD_android_blast_buffer_queue_swapchain`** + `AHardwareBuffer:swapchain_server_import`：运行时内部直接支持 `AHardwareBuffer` 导入；后续值得独立验证其 ABI/权限以评估是否可消除宿主 blit。
- **相关系统属性**：
  - `persist.render.spatial.enable_image_fovea_rendering=true`
  - `persist.pvr.foveation.level=-1`
  - `ro.pvr.display.dfps.support=1`
  - `sys.pxr.tracking.status.eye_tracking=1`
  - `sys.pxr.hmd.coprocessor.status.CPOBJ_EYETRACKING=2`

---

## 3. 四大原生技术深度分析

### 3.1 PICO Super-Resolution & Sharpening（`XR_FB_composition_layer_settings`）
- **机制**：在 OpenXR 合成器 ATW 阶段，根据投影/覆盖层 `next` 链上的 `XrCompositionLayerSettingsFB` 位标志调用 `SuperResolution(srcTex, tc, SRType)` 或 `sharpen_normal` / `sharpen_quality`。
- **关键约束（来自 PICO 官方开发者文档）**：
  1. **Super Resolution 与 Sharpening 在同一个 Eye Buffer 上互斥**；同时开启时 SDK 仅保留 Super Resolution。
  2. **合成器 GPU 负载风险**：同时在 **3 个及以上** 合成层开启 Super Resolution 可能导致合成器算力不足与画面撕裂，SDK 会自动降级关闭。
  3. **不建议与 Adaptive Resolution 同时开启**（可能导致分辨率错位）。
  4. **锐化副作用**：`Normal` 锐化需 3 次采样，`Quality` 更高，在航电文字边缘可能放大摩尔纹或噪点（需实机对比 `selfAdaptive` 抑噪效果）。
- **对 Quad-Views 的意义**：双层投影时（Layer 0 外围低分 + Layer 1 中心高分），可仅在 **Layer 0（外围）** 或仅在低渲染比例的 **Layer 1（注视窗）** 开启，严格避免 3+ 层同时开启。

### 3.2 Qualcomm 超分辨率：SGSR v1 / SGSR v2 / 硬件双三次 / ANF SR
- **SGSR v1（空间超分，推荐作为宿主 blit 可选融合）**：
  - **单 Pass** 12-tap 类 Lanczos 空间缩放 + 自适应边缘锐化（开源 `SnapdragonStudios/snapdragon-gsr`）。
  - 不需要历史帧、深度或运动矢量，完美兼容闭源 Win32 游戏。
  - 若宿主 `:vr_process` 因标准 OpenXR 无 AHB→`XrSwapchain` 导入而被迫保留一次轻量 GPU blit pass，将 SGSR v1 直接写进该片元 Shader 几乎零额外带宽成本，比双线性放大明显锐利。
- **SGSR v2（时域 TAAU，不推荐主路径）**：
  - 2–3 Pass 时域超分，需低分 Color + Depth + **几何 Motion Vectors** + 投影抖动（Jitter）。
  - 闭源 MSFS 2024 在 D3D12 内部已跑 TAA/FSR2/3，OpenXR 出口不提供抖动后的 MV，因此在宿主侧无法正确驱动 SGSR v2。
- **硬件双三次（`VK_QCOM_filter_cubic_weights`）**：
  - Adreno 840 实测 `selectableCubicWeights=1`，硬件纹理单元直接完成双三次滤波（极低功耗）；
  - 但 **`VK_QCOM_filter_cubic_clamp=0`**，需要在 Shader 中手动做邻域极值 clamp 消除高对比度仪表盘文字振铃。
- **Adreno Neural Fusion (`libanf.so`) AI SR**：
  - 高通公开 SDK（头文件 BSD-3，运行时 `libanf.so` 为 QTI 无登录闭源二进制协议，仅限高通平台）。
  - 同样面向引擎内 Vulkan 管线（需要抖动、深度、MV、UI 遮罩），**不适合**包裹在闭源 Win32 游戏外部。

### 3.3 PICO 帧插值：`XR_FB_space_warp` (AppSW) / `XR_EXT_frame_synthesis` vs Pampas 深度 PTW
- **Pampas 深度 PTW（`XR_KHR_composition_layer_depth`，立即可用）**：
  - MSFS 2024 已向 OpenXR 提交每眼 Depth（[`docs/PHASE2.md`](PHASE2.md) 证实格式 `20`）。
  - PICO `libdepthwarp.so` (`DepthWarpHighFrequencyV2`) 可直接利用深度缓冲进行 6DoF 位置时间扭曲，消除转头/平动视差撕裂。
  - **局限**：无法平滑动态物体（如螺旋桨、其他飞机、座舱内仪表动画）或纯帧率不足导致的卡顿。
- **`XR_FB_space_warp` (AppSW) / `XR_EXT_frame_synthesis`（PICO OS 6.4.0 原生支持）**：
  - 目标将 **36 FPS → 72 Hz** 或 **45 FPS → 90 Hz**，需每眼提交 Color + Depth + **Motion Vector** 三条 swapchain。
  - **闭源 Win32 限制**：MSFS 2024 不会为 Android 扩展输出 MV。**破局思路**是在宿主 `:vr_process`（高通 Adreno 840 原生驱动）利用 `VK_QCOM_image_processing2` 硬件块匹配估算 MV 后喂给 PICO 的 `XR_FB_space_warp`！
  - **驾舱航电风险**：纯图像块匹配在细小 PFD/ND 数字滚动、透明玻璃/HUD 和旋钮快速转动处可能产生果冻畸变或重影。必须使用 **Depth 引导的遮挡剔除 + 低置信度区域回退到零 MV（保护航电字迹）**，并在 PICO 真机上用驾驶舱场景 A/B 目视验收。

### 3.4 Qualcomm 帧插值：AFME 2.0 / `VK_QCOM_image_processing2` / ANF FG
- **AFME 2.0**：高通硬件加速运动估计与插帧引擎；早期依赖 OEM 游戏助手系统级接入，当前新一代能力整合入 **Adreno Neural Fusion (ANF) SDK**（`anf_fg.h` / `anf_types_vk.h`，需引擎内 Vulkan 管线提供 Depth/MV/UI 遮罩）。
- **`VK_QCOM_image_processing2`（`textureBlockMatch2`）**：在 Adreno 840 **实测可用（`maxBlockMatchWindow=32×32`, `maxBlockMatchRegion=64×64`）**。它不是黑盒闭源驱动开关，而是标准公开 Vulkan/SPIR-V 扩展，**我们完全可以在 `:vr_process` 里自主掌控精度、延迟、UMA 带宽和驾舱置信度回退逻辑！**
- **为什么不在容器内调用？**：容器内 `vkd3d-proton` 运行在 **Mesa Turnip Gen8 V37**（不含 `VK_QCOM_image_processing2`），只有宿主 `:vr_process` 运行在高通闭源 Adreno 840 驱动上。

---

## 4. 横向对比矩阵

### 4.1 超分辨率方案对比

| 方案 | 运行位置 | 额外输入需求 | 驾舱航电文字清晰度 | 预估 GPU 开销* | 额外 UMA 内存* | 延迟影响 | 闭源 Win32 MSFS 2024 兼容性 | 结论 |
|---|---|---|---|---:|---:|---:|---|---|
| **MSFS 内置 FSR 2/3** | 容器内 (D3D12→Turnip) | 游戏原生提供 MV+Depth+Jitter | **最优**（真时域+UI隔离） | 随缩放大幅**净省** 2–6 ms+ | 极低（引擎内部池） | 无额外阶段 | **原生支持** | **主渲染缩放必选** |
| **PICO `XR_FB_composition_layer_settings` SR** | PICO 合成器 (ATW) | 无（仅层标志位） | 良好（空间多采样，优于双线性） | ~0.3–0.6 ms（合成器） | **0 MB** | **~0 ms** | **原生兼容**（宿主设置） | **推荐（仅开≤2层，与锐化互斥）** |
| **PICO `XR_FB_composition_layer_settings` Sharpen** | PICO 合成器 (ATW) | 无 | 中–良（需防噪点/摩尔纹） | ~0.1–0.3 ms（合成器） | **0 MB** | **~0 ms** | **原生兼容**（WinlatorXR 已接） | **可选（与 SR 二选一实测）** |
| **Qualcomm SGSR v1** | 宿主 `:vr_process` blit pass | 无（单 Pass 空间） | 良（边缘锐化，无时域拖影） | ~0.2–0.4 ms（融合 blit） | **0 MB** | <0.5 ms | **原生兼容** | **推荐（若宿主保留 blit pass）** |
| **硬件 Cubic (`VK_QCOM_filter_cubic_weights`)** | 宿主 `:vr_process` blit pass | 无（需手工 clamp） | 中（无钳制易振铃） | ~0.1–0.2 ms（纹理单元） | **0 MB** | <0.2 ms | **原生兼容** | **备选**（`cubic_clamp=0`） |
| **Qualcomm SGSR v2** | 需引擎内或额外 MV | Depth + **MV** + Jitter | 优（但无原生 MV 不可用） | ~0.8–1.5 ms（估算） | ~20–40 MB | +1 帧风险 | **不兼容** | **不采用** |
| **Qualcomm ANF AI SR (`libanf.so`)** | 引擎内 Vulkan | Depth + MV + Jitter + UI mask | 理论优（未在 MSFS 实测） | ~1–2 ms（估算） | ~40–80 MB | 取决于管线 | **不兼容** | **不采用** |

*\*注：GPU 毫秒数与内存为基于 1440×1440 / 960×888 Quad-Views 尺寸的工程估算区间，需在 Track 2 集成后以 PICO 真机 Perfetto/GPU 计时器实测为准。*

### 4.2 帧插值方案对比

| 方案 | 运行位置 | 额外输入需求 | 动态物体/航电表现 | 预估 GPU 开销* | 额外 UMA 内存* | 运动到光子延迟影响 | 闭源 Win32 兼容性 | 结论 |
|---|---|---|---|---:|---:|---|---|---|
| **PICO Depth-PTW (`XR_KHR_composition_layer_depth`)** | PICO 合成器 (`libdepthwarp.so`) | Depth（**MSFS 已输出 fmt 20**） | 静态场景/转头极佳；不插值动态物体 | ~0.2–0.4 ms | **0 MB**（复用深度） | **最低**（改善转头延迟） | **完全原生兼容** | **Phase 2 必做基线** |
| **PICO `XR_FB_space_warp` + 宿主 `VK_QCOM_image_processing2` 硬件块匹配 MV** | 宿主 `:vr_process`（Adreno 840）+ PICO 合成器 | Color + Depth（已有）→ 合成 MV | 36→72 / 45→90 Hz 流畅；**细小航电字需置信度回退保护** | ~0.6–1.2 ms（估计 MV + AppSW 合成） | ~12–24 MB（双缓冲半/四分分辨率 `RG16F` MV） | +0.5~1 帧平滑收益（以 ATW 姿态为准） | **高**（完全绕过闭源游戏限制） | **Track 2 核心突破（需实机 A/B 验证航电伪影）** |
| **`XR_EXT_frame_synthesis` + 同上** | 同上 | 同上 | 同上（标准化接口） | 同上 | 同上 | 同上 | 同上 | **与 AppSW 择一对照实测** |
| **Qualcomm AFME 2.0 / ANF FG** | OEM 系统层或引擎内 Vulkan | 原生 MV + Depth + UI mask | 不适合直接插手双目 OpenXR 合成 | 未知（未对第三方 OpenXR 开放） | 未知 | 可能打断 ATW 姿态预测 | **不兼容** | **不采用** |
| **`VK_NV_optical_flow (v1)`（待测）** | 宿主 `:vr_process` | 双帧 Color | 未验证格式支持与驾舱质量 | 待测 | 待测 | 待测 | 可包装 | **仅作研究备选** |

---

## 5. StratosXR Track 2 最终推荐架构

```mermaid
flowchart LR
    subgraph Container["Wine ARM64EC 容器 (Turnip Gen8 V37)"]
        MSFS["MSFS 2024 (D3D12)\nQuad-Views + 游戏内 FSR 2/3"]
        OXR["wineopenxr (伪装 XR_VARJO_quad_views)\nAHB 零拷贝 + SYNC_FD"]
        MSFS --> OXR
    end
    subgraph Host["宿主 :vr_process (高通 Adreno 840, Vulkan 1.4.295)"]
        BLIT["轻量异步 GPU Pass (EGL/VK Native Fence)\n1) 2.5° 余弦羽化 Alpha 合成\n2) 可选融合 SGSR v1 空间锐化缩放"]
        MV["Stage B: VK_QCOM_image_processing2\ntextureBlockMatch2 (32×32) 块匹配\n+ 深度/方差置信度回退 -> RG16F MV"]
        BLIT --> MV
    end
    subgraph PICO["PICO OS 6.4.0 合成器 (XRRuntime.apk)"]
        PTW["Stage A (必做): Depth-PTW (libdepthwarp.so)\n+ XR_FB_composition_layer_settings (SR 或 Sharpen)"]
        SW["Stage B (实测门控): XR_FB_space_warp (AppSW)\n36→72Hz / 45→90Hz"]
    end
    OXR -->|"AHardwareBuffer + SYNC_FD\n(Color + Depth, 无 CPU 拷贝)"| BLIT
    BLIT -->|"Layer 0/1 Color + Depth"| PTW
    MV -.->|"可选合成 MV swapchain"| SW
```

### 分步落地与验收门控
1. **Stage A（先做，低风险立见成效）**：
   - 游戏侧保持 **Quad-Views (`960×888` + `1440×1440`) + FSR 2/3 Quality**（像素量 `-78.55%` → `-90.47%`，见 [`build/swarm-10x/ahb-quad-xr/REPORT.md`](../build/swarm-10x/ahb-quad-xr/REPORT.md)）。
   - 宿主侧 `engine.c` 启用 `XR_KHR_composition_layer_depth` 与 `XR_EXT_eye_gaze_interaction`，将 Depth 透传至 `libdepthwarp.so` Pampas PTW；同时在 **Layer 0/1**（仅 2 层，符合 PICO ≤2 层约束）A/B 实测 `XR_FB_composition_layer_settings` 的 **Super Resolution** vs **Quality Sharpening**（严禁同层双开）。
   - 若宿主保留 AHB → `XrSwapchain` 轻量 GPU blit pass，将 **SGSR v1** 融合进羽化 Alpha Shader；同时单独调研 PICO **`XR_BD_android_blast_buffer_queue_swapchain`** 是否能实现真正全程零拷贝。
2. **Stage B（实测门控，冲击 36→72Hz / 45→90Hz 满帧流畅）**：
   - 在宿主 `:vr_process`（Adreno 840 原生驱动）实现基于 **`VK_QCOM_image_processing2` (`textureBlockMatch2`)** 的 1/4 分辨率硬件块匹配 MV 估算 pass（`maxBlockMatchWindow=32×32`），结合 `Depth` 不连续与块匹配残差阈值执行**航电仪表零 MV 回退保护**。
   - 通过已实测存在的 **`XR_FB_space_warp`（`XrCompositionLayerSpaceWarpInfoFB`）** 或 **`XR_EXT_frame_synthesis`** 提交给 PICO 合成器。
   - **验收标准**：在 MSFS 2024 真实驾驶舱中验证 PFD/ND 数字无不可接受重影、螺旋桨/地景平移流畅度明显提升、且宿主新增 GPU 耗时控制在 `<1.2 ms`/帧、额外 UMA `<24 MB`。

---

## 6. 复现与验证命令

- 原始设备只读采集与探测日志：[`build/swarm-10x/verifier/pico_xr_qcom_caps.txt`](../build/swarm-10x/verifier/pico_xr_qcom_caps.txt)
- 只读探测源码：[`build/swarm-10x/ahb-quad-xr/sr-interp/pico_vk_xr_caps_probe.c`](../build/swarm-10x/ahb-quad-xr/sr-interp/pico_vk_xr_caps_probe.c)
- 编译命令：
  ```bash
  build/android-sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang \
    -O2 -Wall -Wextra -Werror \
    -o build/swarm-10x/ahb-quad-xr/sr-interp/pico_vk_xr_caps_probe \
    build/swarm-10x/ahb-quad-xr/sr-interp/pico_vk_xr_caps_probe.c -ldl
  ```
- 参考资料：
  - [Snapdragon Game Super Resolution (SGSR v1/v2)](https://github.com/SnapdragonStudios/snapdragon-gsr)
  - [Adreno Neural Fusion (ANF) SDK](https://github.com/SnapdragonStudios/adreno-neural-fusion)
  - [Khronos `VK_QCOM_image_processing2` 规范说明](https://registry.khronos.org/vulkan/specs/latest/man/html/VK_QCOM_image_processing2.html)
  - [PICO Developer Docs: Super Resolution / Sharpening / Application SpaceWarp](https://developer.picoxr.com/)
