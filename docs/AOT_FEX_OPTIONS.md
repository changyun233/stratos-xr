# FEX 原生代码缓存与静态重编译

截至 2026-12-25，本仓库已在 QEMU user-mode + ARM64 Wine 11.0 和 B3110 的隔离试验前缀上，验证 FEX-2610 本地配对构建的自编 x64 PE 缓存链路。最终配对 `jSV74JnI` 在 B3110 对宽、大两个样本完成正序和倒序四路计时，各 12 轮，部分覆盖样本也核对了命中与 JIT 回退并存。独立设备内存轮已测两个自编样本的客户端峰值 RSS 与缺页。证据限于自编 PE，Steam 版 MSFS 2024 的收益和 FXCC 分阶段 PSS 尚待实测。 [FOC 验收与构建](AOT_FOC.md#pico-四路计时) · [主机运行环境](FOC_WINE.md) · [普通磁盘缓存真机记录](../perfetto_analysis_report.md#hw19-成功取得热缓存及挂载计数)

| 路径 | 产物与适用范围 | 对 Steam 版 MSFS 2024 的意义 |
| --- | --- | --- |
| FEX 普通 `DiskCache` | 将正常运行中 JIT 产生的宿主代码块和重定位写入 FOZ，后续进程按构建、CPU 特征和代码生成配置复用。 | 可在当前 Windows x64 PE 和 Wine ARM64EC 链路上评估。真机 hw19 在进程年龄约 102 秒时有 91,417 次查询、91,414 次成功安装和另行统计的 43,584 次跳过查询。该计数与离线 FXCC 回放分开。 [FEX-2610 发布说明](https://fex-emu.com/FEX-2610/) · [主线缓存源码](https://github.com/FEX-Emu/FEX/blob/1a5f14aa06f4afc078faaf7ac24455f6da3680b3/FEXCore/Source/Interface/Core/DiskCache.cpp) |
| FEX WIP 离线缓存 | 运行来宾采集 code map，再由 `FEXOfflineCompiler64.exe` 生成 FXCC。FEX 将匹配的宿主代码复制进进程缓冲，按当前映像基址和运行时地址重定位，未覆盖的代码继续 JIT。 | 可保留 Steam EXE、Wine、D3D12 和 OpenXR 链路。覆盖范围取决于采集路径和可缓存块。已验证自编 PE，仍需定位 MSFS 启动阶段的实际覆盖、I/O、PSS 和墙钟变化。 [上游 PE 编译器 PR](https://github.com/FEX-Emu/FEX/pull/5546) · [Windows 加载器](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/Source/Windows/Common/ImageTracker.cpp) · [本地验收](AOT_FOC.md) |
| 从可用源码构建 ARM64EC PE | 编译器生成遵循 ARM64EC ABI 的原生函数，与同进程 x64 模块互操作。适合可合法编译及替换的独立库和自有代码。 | 可对自有中间件逐个移植。仓库已验证自编叶函数和公开 zlib 样本，收益取决于输入规模和调用边界开销。闭源 Steam 主 EXE 缺少这条路径所需的源码。 [微软 ARM64EC 文档](https://learn.microsoft.com/en-us/windows/arm/arm64ec) · [自编样本](AOT_SWEEP.md) |

早期 FEX AOTIR 试验缓存中间表示，使用的是当时的 Linux ELF 路径。FEX-2512 的 code map 是后来离线原生代码路径的起点。微软 Prism 也在 Windows 上 JIT 并缓存已翻译的块，缓存由 Windows 服务管理。 [历史 AOTIR](https://skmp.dev/blog/fex-aotir/) · [FEX-2512 发布说明](https://fex-emu.com/FEX-2512/) · [微软 Prism 文档](https://learn.microsoft.com/en-us/windows/arm/apps-on-arm-x86-emulation)

## ARM64EC 离线缓存的公开证据

- FEX 主仓 #5546 已合并，作者报告 WoW64/ARM64EC PE 缓存通过端到端运行时校验，未公布计时。#5655 合入了逐模块缓存查找并排除编译器自身，#5658 为 ARM64EC 缓存使用带 EC 标记的可执行内存。#5441 的按页延迟加载已合并，Windows 在 FEX-2612.1 和核对的主线仍整块加载。 [#5546](https://github.com/FEX-Emu/FEX/pull/5546) · [#5655](https://github.com/FEX-Emu/FEX/pull/5655) · [#5658](https://github.com/FEX-Emu/FEX/pull/5658) · [#5441](https://github.com/FEX-Emu/FEX/pull/5441) · [FEX-2612.1 加载源码](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/FEXCore/Source/Interface/Core/CodeCache.cpp)
- FEX-2609 合入的 #5840 保留编译单元相对重定位偏移。开放 PR #6072 在 FEX-2610 上记录了 FXCC 整个代码缓冲区使用该偏移时的加载故障，并提出序列化重定位、校验 dispatcher 与 Windows 写入缓冲等修复。投稿者在 Poco F6 的 32 位 Android/Wine WoW64 游戏上报告最后一个来宾环境阶段至游戏窗口从 36.9 秒降至 13.7 秒，稳态 FPS 持平，覆盖 3,394 个编译单元和 41,844 个入口。64 位 Steam loader 在该 PR 中提供的是故障复现。所查材料未给出可直接外推到 PICO 上 Steam MSFS 的 ARM64EC 启动数字。 [FEX-2609 发布说明](https://github.com/FEX-Emu/FEX/releases/tag/FEX-2609) · [#5840](https://github.com/FEX-Emu/FEX/pull/5840) · [#6072](https://github.com/FEX-Emu/FEX/pull/6072)
- 上游 #5817 报告 Windows FOC 启动时先初始化日志、后初始化配置的问题。FEX-2612.1 和所核对的主线仍保留该顺序。本地 `aot-foc` 的配对构建使用 Wine builtin 签名，修复配置初始化和采集、生成、加载之间的身份匹配，补上重定位校验及完整性检查。旧宽样本是 258 个捕获入口、265 个安装块，早期主机记录有 538 条重定位。加入预热分支后的最终宽样本是 257 个捕获入口、266 个安装块和 539 条重定位，覆盖 9 个来宾页、14 个 4 KiB 宿主代码页。大样本对应 4,097 个捕获入口、4,106 个安装块和 8,219 条重定位，覆盖 129 个来宾页、209 个 4 KiB 宿主代码页。部分覆盖探针生成 138 个安装块，全输入仍需 JIT 128 个入口，逐个 RVA 与全量对照相符。 [#5817](https://github.com/FEX-Emu/FEX/issues/5817) · [FEX-2612.1 FOC 入口](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/Source/Tools/FEXOfflineCompiler/Main.cpp#L842) · [本地配置补丁](../patches/fex/aot-foc-config.patch) · [本地重定位补丁](../patches/fex/aot-foc-relocations.patch) · [本地验收](AOT_FOC.md)
- 本地新增 `STRATOS_FEX_REPLAY_MAIN=1` 实验构建模式。它在 ARM64EC WIP 回放进程里只查主 EXE 的 FXCC，停用 code map 写回，保留原校验与 JIT 回退。按内容 ID 配置 TSO 规则的依赖仍计算所需摘要，但不查找依赖的 FXCC。普通 FOZ 磁盘缓存沿用原设置。启动性能仍须按进程阶段测量。 [主 EXE 回放补丁](../patches/fex/aot-foc-replay.patch) · [启动阶段定义](BOOT_STAGES.md)

## Windows ARM64EC 的代码驻留成本

下列路径同时核对了 FEX-2612.1 上游源码和最终配对 `jSV74JnI` 的本地 FEX-2610 源码。

- 普通 JIT 和暖 FOZ DiskCache 共用 FEX 上下文的代码缓冲。普通路径按需从 16 MiB 起步，逐次扩至每个缓冲最多 128 MiB。FOZ 在查找命中时将该块复制进普通缓冲，按实际请求推进。WIP 开启后，初始化即选择 128 MiB 共享缓冲，避免扩容丢弃译码。Windows 分配器对这两种代码缓冲均请求 `MEM_RESERVE | MEM_COMMIT`。因此 WIP 的初始共享缓冲比普通路径多提交 112 MiB，实际物理驻留由触页和回收决定。每个线程还有自己的查找缓存地址预留及模拟器栈，代码缓冲按上下文共享。断点导致的私有代码缓冲和旧缓冲代际可能额外共存，128 MiB 也不构成进程总量上限。 [初始化](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/FEXCore/Source/Interface/Core/Core.cpp#L325) · [共享缓冲](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/FEXCore/Source/Interface/Core/SharedCodeBufferManager.cpp) · [查找缓存](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/FEXCore/Source/Interface/Core/LookupCache.cpp) · [FOZ 块复制](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/FEXCore/Source/Interface/Core/JIT/JIT.cpp) · [Windows 分配器](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/FEXCore/include/FEXCore/Utils/AllocatorHooks.h#L44) · [Windows 页状态](https://learn.microsoft.com/en-us/windows/win32/memory/page-state)
- 每个命中的 PE 映像还有一份 FXCC 文件视图和一份按宿主代码大小提交的可执行缓冲。ARM64EC 执行缓冲要求 `MEM_EXTENDED_PARAMETER_EC_CODE`。上游 Windows 以可执行权限映射源文件，本地 Wine/Android 配对改用只读源映射。启用映像时读取元数据、注册入口，一次复制全部宿主代码，然后按页处理重定位并清指令缓存。Windows 的按页首次执行安装仍未实现。Linux 原生前端的预留后按需触页路径不能代表 Wine 中运行的 Windows PE 实现。 [Windows 文件视图](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/Source/Windows/Common/ImageTracker.cpp#L206) · [EC 代码标记](https://github.com/FEX-Emu/FEX/pull/5658) · [缓存安装](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/FEXCore/Source/Interface/Core/CodeCache.cpp) · [Linux 延迟安装](https://github.com/FEX-Emu/FEX/pull/5441)
- 首次映射建立地址范围。随后扫描和复制会触及源文件页并写入私有可执行页。源页可能由系统文件缓存满足，亦可在内存压力下回收。匹配的多个映像会累加各自的代码、文件视图和入口元数据。局部命中还会使用共享 JIT 缓冲容纳回退块。最终本地配对要求 PE 内容、宿主特征、构建和代码生成配置匹配，并在安装时重定位到当前映像与运行时地址。开启逐块校验另有重编译的临时代价，测量正常重放应单独记录。只读主程序模式减少依赖项的缓存查询与安装，仍经过 WIP 的 128 MiB 初始分配。 [Windows 文件视图与保留对象](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/Source/Windows/Common/ImageTracker.cpp#L221) · [复制和校验路径](https://github.com/FEX-Emu/FEX/blob/FEX-2612.1/FEXCore/Source/Interface/Core/CodeCache.cpp) · [本地配置](../patches/fex/aot-foc-config.patch) · [只读主程序模式](../patches/fex/aot-foc-replay.patch)

在 16 GB UMA 上，风险来自首次整块安装与 Wine、GPU、媒体和内容加载的峰值重叠。当前两个探针的 FXCC 分别为 96,480 和 1,419,360 字节，可执行代码分别为 57,344 和 856,064 字节。这些尺寸和计时不足以给出实际峰值 PSS、匿名脏页、源文件驻留或设备读盘字节。也不能从 Windows 的提交语义推断 Wine/Bionic 的实占内存。 [本地计时与覆盖](AOT_FOC.md#pico-四路计时) · [项目内存预算](PORTING_PLAN.md) · [Linux PSS 与映射统计](https://www.kernel.org/doc/html/latest/filesystems/proc.html)

独立设备内存轮已用同一配对完成两种规模、四条路径各 12 次客户端观测。4,097 入口样本的峰值 RSS 中位数为 JIT 24,336、暖 FOZ 27,310、常规 FXCC 25,668、只读主程序 FXCC 25,546 KiB。该轮测量客户端累计缺页与驻留高水位。持久 wineserver、阶段 PSS 与物理读盘量需各自采样。 [设备内存验收](AOT_FOC.md#设备内存诊断状态)

下一项内存测量沿用现有 4,097 入口自编样本和相同配对，轮换四种模式。在 FEX 初始化后、目标 FXCC 安装前后以及进程正常退出前分别标记时间，记录共享代码缓冲和单个映像分配的地址范围、大小、安装时长与缺页。按 Android PID 读取进程 PSS、匿名和文件页 PSS、SwapPss 与系统 MemAvailable。能读取 `smaps` 时再按映射分辨源文件和可执行目的页，同一进程只统计一次。用已读热缓存与已报告的首次触页状态标注每轮，保留温控和全覆盖验收。 [Linux 进程采样字段](https://www.kernel.org/doc/html/latest/filesystems/proc.html) · [现有设备验收](AOT_FOC.md)

## 从现成 x64 二进制做静态翻译

| 公开方案 | 实际范围与代价 | 对当前目标的适用性 |
| --- | --- | --- |
| MirrorBall 预印本 | Linux x86-64 ELF 提升到 LLVM IR，再生成可独立执行的 Linux AArch64 程序。12 个 SPECint 2006 程序通过参考工作负载。相对源码 AArch64 构建，9 个单模块项目平均慢 6.64 倍，纳入 3 个拆分编译的项目后平均慢 12.33 倍。同 ISA 重编译的磁盘体积平均膨胀 74 倍。 | 量化了保守静态翻译的开销。实验面向 Linux ABI，公开结果未覆盖 Windows PE、ARM64EC 或 DX12。 [论文与评估](https://arxiv.org/html/2609.16423v1#S8) |
| Akatsubaki | Windows PE32+ 路线目前实现 Swift 解析器，可读取 AMD64 PE 头、导入及 DIR64 重定位。文档将指令提升、ARM64 代码生成和 Windows 运行时列为后续阶段，当前记录为源码审查。其 ElevatorII 是单独的 Linux ELF 研究。 | 可参考 PE 元数据处理。当前实现还不能翻译或运行 Steam 游戏。 [实现计划与当前范围](https://akatsubaki-emu.github.io/docs/windows-arm64-static-translation) |
| NightSight Recomp Framework | 已公开 x64 PE/DLL 到 C 的转换器，将生成代码、每游戏配置及自有运行时编译成 Apple Silicon 应用。项目列出 SSE4.2 和部分 x87，明确缺少 AVX，主要展示 macOS 路径。 | 是有实现的逐游戏静态移植框架。当前指令和宿主范围不足以直接运行需要 AVX2、DX12 和 OpenXR 的 Steam MSFS 2024。 [项目说明](https://github.com/NightSightProductions/Recomp-Framework) · [翻译管线与指令覆盖](https://github.com/NightSightProductions/Recomp-Framework/blob/main/docs/how-it-works.md#translator) |
| McSema / rev.ng | McSema 支持提升 Windows PE 到 LLVM bitcode，仓库已归档。rev.ng 支持 PE/COFF 输入与反编译，其文档中的 `recompile` 产物为 Linux x86-64 ELF。 | 可用于分析及有界试验，当前资料未展示通用的 Windows x64 PE 到可直接替换的 ARM64EC 游戏构建。 [McSema 主仓](https://github.com/lifting-bits/mcsema) · [rev.ng 输入格式](https://docs.rev.ng/references/analyses/) · [rev.ng 重编译产物](https://docs.rev.ng/references/artifacts/#recompile) |

对 StratosXR，可继续独立测量普通 FOZ 和 FOC 的安装、回退、启动时间与内存。两者维持原始 x64 PE 和现有图形链路。静态重编译方案仍需要另证指令覆盖、动态代码、导入、TLS、SEH、Steam 服务，以及 DX12/OpenXR 兼容性。当前公开证据支持用 FOC 评估已有启动轨迹，未证明能直接生成原生 Steam MSFS 2024。 [FOC 验收](AOT_FOC.md) · [项目移植约束](PORTING_PLAN.md)
