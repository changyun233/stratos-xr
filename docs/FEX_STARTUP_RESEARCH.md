# FEX 执行优化与 100 秒启动

截至 2026-12-24，PICO B3110、Steam Win32 27379955 的完整内容基线为 **349.33–351.87 秒到可交互主菜单**，仍需节省约 250 秒。先复测按页失效的收益，同时定位 VFS 和世界加载中反复执行的翻译代码。上游现有优化没有可用于承诺 100 秒的整机证据。 [实机基线](DIRECT_BOOT_PROFILE.md) · [目标口径](BOOT_100S_DESIGN.md)

## 版本和现有证据

- APK 自带 FEX 2609。完整启动对照使用补丁版 **FEX 2610 / 14c92681f4d62cf84d901460e0358de09c8847a7** 的 ARM64EC PE `libarm64ecfex.dll`，两轮用同一 DLL，通过 `--fex-mode oryon-10x` 启用按页失效与统计。该构建已有 128 位 SVE 的 gather 路径修补和 `-mtune=oryon-1`。编译器调优影响 DLL 本身，JIT 的 ARM64 指令由 FEX 发射器选择。 [构建脚本](../scripts/build-window-fex.sh) · [本地 SVE 补丁](../patches/fex/oryon-sve128-nogather.patch)
- 按页失效单轮第四组减少 25.825 秒，主执行占主要变化，记录 146 次局部失效。早期对照主线程频率 1901 对 2745 MHz，且先后顺序和缓存未配平。下一次用相同计数条件复测，独立记录全局失效、容量清除和重复编译，才能估算机制本身的收益。放宽向量和 memcpy/memset TSO 的一轮未创建交换链，严格 TSO 保留。 [Direct 启动对照](DIRECT_BOOT_PROFILE.md)
- 第 353.27 秒 `CompileBlock` 累计 59.15 秒，含并发执行的查找、同步等，磁盘命中为零。即使把计时全当可消除的串行工作，也填不满约 250 秒缺口。链接节点回收在 VR 菜单样本把新增 IR 翻译从 443 降至 40，计时仅从 1.249 降到 1.150 秒，新图速率近似，较高的 PSS + SwapPss 也使该候选继续保持可选。 [启动设计](BOOT_100S_DESIGN.md) · [回收对照](FEX_PRIVATE_EXEC.md)

## 按关键路径安排实验

| 优先级 | 可落地实验 | 进入下一轮的证据 |
|---|---|---|
| 1 | 在现有 2610 PE 的进程内维护有上限的宿主代码范围与代际，给诊断短窗中的采样归入生成代码、dispatcher、helper 或其他公开模块。离线只输出阶段、线程角色、IR 指令类别、块大小、直接链接命中和溢出等聚合分布，失效后退休旧范围，匿名未归因保留未知。通过调度和唤醒关系关联主线程与当下关键工作线程。 | 先比较 VFS 主执行、通知和世界加载。采集版与计时版分开。热点类别必须在关键路径上覆盖足够的运行时间，才能用自有等价夹具决定是否改写。现有统计页给出了按线程区分原生编译活动的起点。 [计数器](FEX_PROFILE_STATS.md) · [工具局限](TRANSLATION_PROFILERS.md) · [上游固定版 JIT](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/FEXCore/Source/Interface/Core/JIT/JIT.cpp) |
| 2 | 若重复热点集中在 flags、字节拼接、shuffle 或加载短循环，先试一项 ARM64 发射模式。回移 2612 `PSHUFD` 常见模式或 SVE 除法减指令，以采样选取。2610 已含 SSE4.2 字符串和特定 AVX gather 优化，继续检查其在 Oryon 128 位上的实际指令序列、寄存器溢出和已执行占比。2611 的 128 位除法内联需要先观测对应 helper，发布说明的约 5 倍是算子测量。 | 合成差分覆盖 flags、边界值、异常及对齐，测动态 ARM 指令、耗时与代码字节。热点跨多个阶段且预估可省至少 10 秒才做完整菜单 A/B。 [2610](https://fex-emu.com/FEX-2610/) · [2611](https://fex-emu.com/FEX-2611/) · [2612](https://fex-emu.com/FEX-2612/) |
| 3 | 若 dispatcher 或间接退出是热点，统计 L1 未命中、跨块回退、可链接退出和原生 ARM64EC 转入次数。先比较单独的 `Multiblock` 或较小的 `MaxInst`，同时观察编译尾部、运行时间、链接率和缓存体积。若常见短分支集中，再研究定向布局和链接，保留 SMC、异常、单步、线程迁移与缓存代际语义。若耗时落在公开 Wine DLL 和原生跨界，可把热点 DLL 与等价 API 的 ARM64EC 构建单列对照。 | 分辨 L1 命中、链接成功与反复编译，避免靠减少静态块数判优。若主要阻塞来自目录、服务或渲染，由对应层处理。 [2610 固定配置](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/FEXCore/Source/Interface/Config/Config.json.in) · [本地链接与预留实验](WINDOW_TRANSLATION_MEMORY.md) |
| 4 | 若严格 TSO 的热负载落在栈、向量或原子序列，核实设备及 PE 路径实际探测到的 ARM 特性。只做保留 x86 内存排序和故障边界的定向降指令实验，配套并发 litmus 与边界用例。 | 上游区分了某些芯片的对齐原子特性、FEAT_LRCPC3 与特定平台的硬件 TSO。PICO 核心型号或 SVE 向量宽度不能证明其中任一特性可用。 [上游内存排序分析](https://fex-emu.com/Scourge-of-emulation/) |

2611 的 MinGW `preserve_all` 可在完整精度 x87 helper 热时作为定向移植。先核对编译器版本条件，验证展开、异常和 ARM64EC 互操作，再测调用前后的 spill。2612 还改用 Wine 的新 ARM64EC AVX 支持，整版升级需要联测 Wine 配套、UnixLib、既有私有补丁与 XR，先回移能通过独立测试的发射器变更更容易解释结果。 [上游构建检查](https://github.com/FEX-Emu/FEX/blob/main/CMakeLists.txt) · [2611](https://fex-emu.com/FEX-2611/) · [2612](https://fex-emu.com/FEX-2612/) · [本地 UnixLib 材料核查](TRANSLATION_PROFILERS.md)

## 编译与缓存的独立预算

FOZ 缓存只在确认热启动有可安装命中、且读入和重定位快于重编译时纳入。2610 默认上限 1 GB，另有可选内存缓存。用现有统计对比 `HitInstalled`、`JitCompleted`、安装耗时与关键路径，隔离首次和稳态进程。当前 UMA 后段压力下，额外内存缓存优先级低。早期 ELF AOT IR 实验不能说明 ARM64EC PE 有同样收益。上游维护者给通用静态重编译提议的方向是后续运行的代码缓存。现有 ThinLTO 合成探针首次遍历仅改善 4.65%、热执行改善 1.02%，通用构建优化继续排在热点发射之后。 [2609 FOZ](https://fex-emu.com/FEX-2609/) · [2610](https://fex-emu.com/FEX-2610/) · [历史 AOT IR](https://skmp.dev/blog/fex-aotir/) · [上游讨论](https://github.com/FEX-Emu/FEX/discussions/5616) · [本地探针和缓存统计](WINDOW_TRANSLATION_MEMORY.md)

整轮 A/B 保持相同内容、联网服务和默认硬解，交替运行顺序，单列缓存状态、频率、PSS、SwapPss、PSI 与调度等待。用完整可交互菜单的 `CLOCK_BOOTTIME` 上界验收，保留人工输入时间。以 350 秒为基线，即使热点加速 5 倍，也要覆盖约 89% 的端到端关键路径才能单独达标。预算采用可归因且不重叠的墙钟时间，同时报告同内容原生 x86 主机对照。 [计量方案](BOOT_100S_DESIGN.md)

## 真机短窗的执行归因

在 [Direct 补充实测](DIRECT_BOOT_PROFILE.md) 中，当前 2610 的 `SharedCodeBufferManager.cpp` 分配 16、32、64、128 MiB 的缓冲区，最后 4 KiB 为保护页。探针轮早期在进程映射里观察到一个匿名、可执行的 16 MiB 减 4 KiB 区间，后接连续不可访问区间，未看到 FEXMemJIT 名称。Windows 端 `Source/Windows/Common/FEXUnixLib.cpp` 在 Unixlib 不可用时会略过 VirtualName。仅凭尺寸不能确定代码所有者。

[boot-anonymous.sql](../tools/xr/boot-anonymous.sql) 对旧 APK 的严格 TSO 对照轮按线程角色与硬件事件独立计数。表内是尺寸符合的匿名叶样本数 / 该角色全部叶样本数，包含未映射样本。取两次加载早期窗口和五次第四组窗口。事件是独立的 per-CPU 采样源，不能合并计算 IPC 或墙钟收益。

| 阶段与角色 | CPU 周期事件 | 指令事件 |
|---|---:|---:|
| 约第 12–17、39–44 秒主线程 | 545 / 545 | 788 / 788 |
| 第四组主线程 | 466 / 558 | 523 / 580 |
| 第四组普通工作线程 | 1693 / 2042 | 2014 / 2295 |
| 第四组渲染线程 | 132 / 906 | 67 / 1026 |

[真机代际核验](BOOT_JIT_PROFILE.md)已将第四组普通工作线程的 1484 / 1633 个周期样本归到存活的 FEX 代码缓冲区。接下来要识别反复出现的热点对应的翻译块，区分有效计算、轮询和依赖等待。
