# StratosXR

面向 **PICO Space Pro**（3nm 骁龙至尊空间计算处理器 + PICO Luna 空间感知协处理器 + 16GB LPDDR5X）的 **Microsoft Flight Simulator 2024（Steam Win32 / DirectX 12）** 高性能端侧移植与 OpenXR 零拷贝运行时工程。

## 真机进展

[窗口启动](docs/PHASE1.md#pico-系统窗口)已在 PICO Space Pro 上验证。游戏启动时保留系统环境，窗口可以移动，右侧按钮可打开 PICO 系统键盘。默认启动不创建 OpenXR 会话。

[Phase 1 真机验证](docs/PHASE1.md#首次登录后的加载) 已在 PICO Space Pro 上完成 Steam 与 Xbox 登录，进入 MSFS 2024 的 2D 主界面。此次使用[独立测试容器](docs/PHASE1.md#pico-上的第二次独立测试)与临时授权的官方 Steam CEF。Steam 重启可自动登录，微软页面支持 PICO 系统键盘。头显内已确认自由飞行等菜单按钮和背景正常显示。默认轻量容器仍停在 Xbox Network 关联页。

[Phase 2 真机试验](docs/PHASE2.md) 已在头显中确认 MSFS 的立体画面和转头跟随，并打开自由飞行地图。当前用 WinlatorXR 预览复制，每眼 640×720。独立 SPIR-V 缓存[复测](perfetto_analysis_report.md)中主菜单为 12.56 FPS，自由飞行地图两个一分钟窗口分别为 13.65 和 13.43 FPS。地图初测约 2.14 FPS，两轮条件有差异。尚未验证驾驶舱和流畅飞行。

## 目标架构

```text
MSFS 2024 (x86_64, DX12, Native OpenXR Quad-Views + FSR 2/3)
  ├── CPU 转译: FEXCore (ARMv9 128-bit SVE2 加速 AVX2) + Proton 11 ARM64EC
  ├── 图形转译: vkd3d-proton (UMA 4GB/5GB 显存钳制) -> AdrenoTools (Mesa Turnip Gen8)
  └── 空间桥接: 定制 wineopenxr (ARM64 unixlib)
        ├── 零拷贝交换链: XR_KHR_D3D12_enable <-> AHardwareBuffer <-> XR_KHR_vulkan_enable2
        └── 算力削减 ~78%: PICO Luna 10ms 眼动追踪 -> Quad-Views ETFR + 36->72Hz SSW
```

## 详细设计文档

完整的硬件约束分析、子模块源码级差距审计（Gap Analysis）、跨驱动 `AHardwareBuffer` 零拷贝链路、PICO Luna 眼动 Quad-Views 方案、16GB UMA 内存配额规划及四阶段里程碑路线图，请参阅：

- **[docs/PORTING_PLAN.md](docs/PORTING_PLAN.md) — StratosXR 详细移植架构与实施计划**

## 目录结构

```text
stratos-xr/
├── AGENTS.md           # AI Coding Agent 开发规范（编译工具链、跨驱动 AHB 铁律、ABI 陷阱与子模块规则）
├── docs/
│   └── PORTING_PLAN.md # 完整架构设计、源码差距分析、16GB 内存预算与四阶段实施路线图
├── external/
│   ├── WinlatorXR/     # [Submodule] git@github.com:changyun233/WinlatorXR.git (branch: cmod_bionic)
│   └── Proton/         # [Submodule] git@github.com:changyun233/Proton.git (branch: proton_11.0, 默认非递归)
├── bridge/             # 跨层零拷贝桥接器设计、AHardwareBuffer 互操作与 Luna 眼动 Quad-Views 胶水代码
├── configs/            # 16GB UMA 显存防爆钳制配置 (dxvk.conf)、Oryon Gen3 FEX 配置与容器环境变量
├── patches/            # 针对 wineopenxr 去 SteamVR 化、vkd3d-proton AHB 扩展注入等独立补丁集
└── scripts/            # 按需浅拉取子模块、构建与设备部署脚本
```

## 子模块管理（省空间非递归策略）

`external/Proton` 上游包含十余个桌面端大型嵌套子模块（全量递归拉取约占 ~20GB）。本仓库在 `.gitmodules` 中对 `external/Proton` 启用了**非递归策略**——默认仅拉取 Proton 顶层仓库（其中已直接包含核心的 `wineopenxr/` 源码目录）。

```bash
# 1. 初始化/同步两个顶层子模块（仅拉取 WinlatorXR 与 Proton 顶层源码，极速省空间）
./scripts/sync-submodules.sh --base

# 2. [阶段二按需] 浅克隆 Proton 内部的 vkd3d-proton 子模块（用于开发 AHardwareBuffer 互操作）
./scripts/sync-submodules.sh --with-vkd3d

# 3. [阶段二按需] 浅克隆 Proton 内部的 wine 子模块（用于交叉编译 wineopenxr）
./scripts/sync-submodules.sh --with-wine

# 4. 查看当前子模块状态与磁盘占用
./scripts/sync-submodules.sh --status
```

## 分阶段推进路线

- **Phase 1 — 2D 虚拟巨幕基线验证**：编译 `external/WinlatorXR` (`cmod_bionic`) PICO APK，导入 `Proton-11-ARM64EC.wcp` + `FEXCore.wcp` + `Turnip-Gen8.zip`，加载 `configs/msfs2024-uma.dxvk.conf` 显存预算钳制，在 2D 模式下跑通 Steam 版 MSFS 2024 的 Xbox Live 登录、Azure 流式地形加载与 16GB 内存稳定性。
- **Phase 2 — DX12-OpenXR 零拷贝双目闭环**：在 `external/Proton/wineopenxr` 合入去 SteamVR 化补丁并直连 PICO OS 6 `libopenxr_loader.so`，基于 `AHardwareBuffer` 用 D3D12 `hello_xr` 跑通零拷贝双目亮屏。
- **Phase 3 — PICO Luna 眼动 Quad-Views 与外设接入**：透传 `XR_EXT_eye_gaze_interaction` 与 Quad-Views 四视图扩展，激活 MSFS 2024 原生注视点渲染，并完成空间手柄 / USB HOTAS 摇杆映射。
- **Phase 4 — 管线缓存与 72Hz/90Hz SSW 调优**：打包 `vkd3d-proton` 持久化着色器缓存，锁定 36/45 FPS 配合 PICO Spatial Engine 异步空间插帧。
