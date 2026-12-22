# Android 16 上的 FEX ARM64EC 与 Wine 性能剖析

目标为从创建进程到可交互菜单的启动时间。环境为未 root 的 PICO Space Pro、Android API 36、可分析的调试 APK、Bionic Wine 与 ARM64EC FEX。保持 `security.perf_harden=1`，只讨论本地的数字统计和公开组件符号。以下将本机观测与上游支持的功能分开。调研日期为 2026 年 12 月 22 日。

**优先补齐同一轮、同一阶段的主线程编译工作量和直接回收时间。** 空载检查已确认系统能采到 PSI 和八核频率。自有线程探针已读到私有 ProfileStats 计数。还不能把每次翻译的平均成本、主线程等待回收的时间或实际 DDR 流量直接读出来。无须先更换采集器。

| 问题 | 当前可用性 | 结论与下一步 |
| --- | --- | --- |
| 主线程在运行、排队还是休眠 | 已实测调度事件 | 沿用 Perfetto 的 sched_switch、sched_waking 和 CPU 频率。按实际共同覆盖时间统计 |
| 编译器在做什么 | 已实测公开 FEX 叶帧及自有探针统计 | 保留同版本符号对齐。增加按阶段、按线程角色的累计编译数，分辨工作量与单位成本 |
| 硬件周期、指令 | 已实测两个独立的按 CPU 采样流 | 不能据此给出主线程 IPC。追加缓存未命中也只能先验证可用性 |
| 内存压力与回收 | 系统换页和 PSI 已实测，逐线程直接回收待验证 | 在世界加载窗口补充 vmscan 起止和 PSI，不能把全部阻塞归因于换页 |
| GPU 活跃与内存占用 | 已有内核事件，查询还列出 android.gpu.memory | 可以看 UID 工作区间和内存量，无法直接推算带宽 |
| DDR 读写带宽 | 目前没有可用证据 | 本机 Perfetto 未登记 GPU 计数器源。高通工具需单独验证能力与权限，不能承诺可采 |
| MangoHud、Tracy、Wine relay | 当前链路缺少必要实现或构建支持 | 不作为当前启动采样的前提 |

## 已有采样与缺口

[hw39 记录](../perfetto_analysis_report.md#hw39-合并优化版及-android-性能工具验证)中，挂载期 5.42 秒调度窗口的主线程运行 4.075 秒、就绪 0.824 秒。两次单独的 CPU 时间采样分别有 200/359 和 200/320 个主线程叶样本归到 FEX 本体，挂载后只有 9/174。各窗口独立，不能相加或套用到整段。匿名代码执行样本保留为未归类，不据此推断客体函数、来源或编译时间。

[现有脚本](../scripts/record_boot_profile.py) 核对进程创建标识、构建与安全属性，用两个 47 Hz 的独立 `linux.perf` timebase，按需另开调度缓冲。恢复原保护后的联合样本有 1099 和 1123 条按 CPU 的记录及 4.969 秒调度覆盖。这一轮在菜单中，只验证工具。两个 leader 的采样时间、CPU 与计数区间独立，调用栈的 PID 过滤也不等于只计这个线程的事件。即使将记录和调度切片相交，也只能评估运行重合度。设备上的同组 followers 两次仅留下少量元数据。不要用两流相除求线程 IPC。[Perfetto 的硬件事件与调用栈说明](https://perfetto.dev/docs/getting-started/cpu-profiling)

同日 09:51:15，主线只读检查 `perfetto --query` 时已登记 `linux.perf`、`linux.ftrace`、`linux.sys_stats`、`android.heapprofd` 和 `android.gpu.memory`。没有匹配 `gpu.counters`、`gpu.render` 或 `gpu.work` 的生产者，含厂商后缀。shell 无权读取 `/proc/pressure/memory` 或 `/sys/kernel/tracing/available_events`。此时 `security.perf_harden=1`。服务查询与实际数据都要核对，例如已测的 `power/gpu_work_period` 来自 `linux.ftrace`，不依赖单独的 gpu.work 数据源。shell 的读取结果也不能代替系统采集服务的结果。

保留现有 Perfetto 路径。hw39 的 Simpleperf stat 试验另有子命令错误，试验期间发现安全属性曾偏离原值，变更时刻未连续观察，不能确定因果。该组计数已排除。无需重复这个试验或更改设备保护。

## FEX 的三种不同机制

本项目构建脚本锁定 [FEX 2610](https://github.com/FEX-Emu/FEX/tree/14c92681f4d62cf84d901460e0358de09c8847a7)，具体开关以[构建脚本](../scripts/build-window-fex.sh)和已准备的 core-lto 构建树为准。[FEX 发布说明](https://fex-emu.com/FEX-2503/)将外部读取的统计量与 Tracy 时间线分开介绍。二者的开关和依赖不同。

### ProfileStats 和 MangoHud

[MangoHud 的 fex_stats](https://github.com/flightlessmango/MangoHud) 能显示 FEX 提供的统计。[ARM64EC 入口](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/Source/Windows/ARM64EC/Module.cpp) 在 Wine 环境且 ProfileStats 打开时建立 WIN_ARM64EC 统计分配器。此路径独立于时间线构建开关。能设置选项并不保证有数据。

1. [Windows 分配器](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/Source/Windows/Common/SHMStats.cpp) 调用 [UnixLib 桥](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/Source/Windows/Common/FEXUnixLib.cpp)。桥不可用时分配返回空结果。[上游 Linux 侧实现](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/Source/Windows/UnixLib/FEXUnixLib.cpp) 使用 POSIX shm_open 与 shm_unlink。它们在 [Bionic 的缺失接口清单](https://android.googlesource.com/platform/bionic/%2B/main/docs/status.md) 中。Wine 使用的其他共享内存机制不能自动满足这个调用约定。
2. 只读核对项目内公开包的**文件名清单**。Proton 11.0-2 的 `proton-11.0-2-arm64ec-wxr-vr.wcp` 未见 `libarm64ecfex.so`，随附 `fexcore-2609.tzst` 只列出两个 PE DLL。独立的 2610 构建目标为 arm64ecfex，Linux [UnixLib 另有目标](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/Source/Windows/UnixLib/CMakeLists.txt)。这能说明现有构建材料不足以证明标准通路已就绪，未据此断言实际设备上没有其他组件。
3. [统计槽](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/Source/Common/SHMStats.cpp) 可被复用，ARM64EC 入口传入 Windows GetCurrentThreadId。不可直接把它当作调度轨道里的 Linux TID。读取时还需核对版本、应用类型、槽大小与存活区间，禁止对换代槽作差。
4. [SHMStats.h](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/FEXCore/include/FEXCore/Utils/SHMStats.h) 在 ARM64 上读取 CNTVCT_EL0。它是按固定频率前进的虚拟计时器，包含线程被抢占的间隔。[Core.cpp](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/FEXCore/Source/Interface/Core/Core.cpp) 的 AccumulatedJITTime 从 CompileBlock 开头进入统计，包含查找、命中、等待和编译。AccumulatedJITCount 在编译尝试前增加。锁等待及磁盘查询可能嵌套于外层时间，不可再相加。

已有 [PE 缓存统计](../patches/fex/window-cache-stats.patch) 可以区分尝试和完成，但汇总后无法区分主线程。另有独立的 [ProfileStats 适配器](FEX_PROFILE_STATS.md)，通过 PE 文件映射记录原生计数、存活槽和退役汇总，不依赖 MangoHud。自有探针已验证文件映射和计数读取，详见下方实测。

### Tracy 和 GPUVis

已准备的 `build/core-lto-current/fexbuild/CMakeCache.txt` 中 ENABLE_FEXCORE_PROFILER 为 OFF。虽然缓存中后端名为 gpuvis，[作用域宏](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/FEXCore/include/FEXCore/Utils/Profiler.h) 实际为空。[FEX 的 CMake 配置](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/CMakeLists.txt#L123-L147) 明确拒绝 MinGW 与 Tracy 的组合，且 FEX 的 Tracy 配置会关闭采样和调用栈。即使 [Tracy 自身](https://github.com/wolfpld/tracy) 支持 Android，也不代表对应 ARM64EC PE 可以链接它。

[Profiler.cpp](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/FEXCore/Source/Utils/Profiler.cpp) 还需要按名称或路径匹配目标，ARM64EC 入口传入两个空字符串。GPUVis 则尝试直接打开 trace_marker。Android 系统服务能采 ftrace，不代表 Wine PE 能打开相同路径。两者都不能只靠运行时参数补齐。即使时间线可用，逐次记录数百万编译及其子阶段也会增加开销。

### Linux JIT 命名

[上游 JitSymbols.cpp](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/FEXCore/Source/Common/JitSymbols.cpp) 生成 Linux perf 约定的 `/tmp/perf-<pid>.map`。GlobalJITNaming 将代码缓冲区整体标为 FEXJIT，指向**已生成代码的执行区间**，无法单靠这个名字量出编译耗时。LibraryJITNaming 和 BlockJITNaming 产生更细的客体信息及额外写入，不纳入方案。

[Windows CRT](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/Source/Windows/Common/CRT/IO.cpp) 处理 PE 文件路径。无 UnixLib 时 GetPID 还可能返回 Windows 进程号。当前没有证据证明该文件能落到 Linux 采集端期望的位置或由 Perfetto 自动读取。继续[仅对齐同版本开源 FEX 符号](../scripts/fex_samples.py)。命名选项和客体符号都不需要开启。

## Wine 跟踪的实际边界

按 [Dawn 42 的来源核对](WINE_BIONIC_RUNTIME.md)，应查看对应的公开 Proton Wine 修订，不能将通用桌面 Wine 的功能列表直接等同于此构建。

- [上游 Unix 调试实现](https://github.com/wine-mirror/wine/blob/master/dlls/ntdll/unix/debug.c)的 WINEDEBUG 是按通道输出的文本。目标版本的 [debug.c](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/dlls/ntdll/unix/debug.c#L288-L339) 中 ftracelog 会尝试把日志写入 trace_marker。时间戳及 Windows 线程号不能自动与 Perfetto 的 BOOTTIME 和 Linux TID 对齐。大量逐调用文本会影响启动，且可能含业务参数。不要在真实负载中开启全量 relay、server 或文件日志。
- 对照[通用 relay 实现](https://github.com/wine-mirror/wine/blob/master/dlls/ntdll/relay.c)，目标 [relay.c](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/dlls/ntdll/relay.c#L37) 的分支明确排除 `__arm64ec__`。在该分支里 RELAY_SetupDLL 为空，RELAY_GetProcAddress 原样返回。此结论限于该 PE 构建，不能外推到所有 Wine ABI。目标 [NtTraceControl](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/dlls/ntdll/unix/debug.c#L439-L449) 记录 FIXME 后返回成功。该返回值不足以证明 ETW 会话成立。
- 如果需要具体 Wine 工作区间，先用现有 Linux 调度和开源 Wine 的符号归类。只有在公开组件占比显著而符号不足时，才在独立的自有 Bionic 诊断构建内用 [NDK ATrace](https://developer.android.com/ndk/reference/group/tracing) 发出少数固定标签的阶段事件，或按类别累计等待次数和耗时。目标 SDK28 应优先选用已支持的 beginSection/endSection，在同一线程成对写入，先用自有程序核对能否被捕获。不要从 PE 的每次编译跨 ABI 打点。

## 高通平台上的调度、内存与带宽

**调度已有直接证据。** [Perfetto 调度事件](https://perfetto.dev/docs/data-sources/cpu-scheduling)能区分 running、runnable 和其余线程状态。按[现有质量复核](BOOT_PROFILE.md)，hw39 的联合轨迹中主线程实际运行在 CPU0–5，频率变化只见 CPU6–7。不要用其他核的频率代替主线程。下方空载检查已验证 linux.sys_stats 的 `cpufreq_period_ms` 可补齐各核轮询点。仅在 CPU 编号和时间覆盖都匹配时关联。频率上限与实际频率也要分列。

**压力和容量已有部分证据。** [当前配置](../configs/vr-perfetto.pbtxt) 已采 MemAvailable、SwapFree、换入换出及大缺页，不要再用相同指标重复开一轮。新增候选按优先级排列。

1. 配对 [vmscan 的直接回收事件](https://android.googlesource.com/platform/external/perfetto/%2B/refs/heads/main/protos/perfetto/trace/ftrace/ftrace_event.proto)，同时保留 sched_switch 和 sched_waking。按同一线程生命周期配对 begin/end，裁到有效窗口，排除缺端、丢包或未配对记录。按时间并集统计回收区间，再与 running、runnable、阻塞取交集。直接回收可能消耗 CPU，不能把它整段当成额外等待或与调度用时重复相加。
2. [SysStatsConfig](https://perfetto.dev/docs/reference/trace-config-proto) 支持 `psi_period_ms`、`cpufreq_period_ms` 与 `devfreq_period_ms`。本机已同时接受三个字段，空载只有 PSI 和 CPU 频率出数。PSI 的 memory some、full 分别衡量部分任务和所有非空闲任务因内存压力停顿的时间，两者存在包含关系。若读到的是原始累计值，按 [Linux PSI 定义](https://docs.kernel.org/accounting/psi.html)用增量与同钟窗口计算，若已转换为轨道值则按该轨道单位解读。PSI 无法直接分摊给游戏主线程。devfreq 是频率，不能当作已传输字节数。
3. [heapprofd](https://perfetto.dev/docs/data-sources/native-heap-profiler) 已登记，默认只采样经过 malloc/free 或 new/delete 的分配。FEX 自定义分配器、直接 mmap、Wine 虚拟内存和 GPU 总分配均不能假定能完整覆盖。只适合已有 Bionic 堆增长证据的自有程序微测，先验证附着与开销。当前没有必要为了查换页启动完整堆采集。

**DDR 带宽尚未验证。** [Qualcomm Profiler 用户指南](https://docs.qualcomm.com/doc/80-54323-2)列出 CPU、GPU 和总 DDR 带宽及利用率，并说明按设备动态发现能力。厂商指南列出的能力不等于此设备、此系统构建下有可读计数器。旧版 [Snapdragon Profiler 支持页](https://www.qualcomm.com/developer/software/snapdragon-profiler/support) 的 root 限制明确涉及其 Vulkan Trace Capture，不能从这个条款推出所有 CPU、调度或 DDR 指标都需要 root。两款厂商工具均不作为本项目开源采集链的前提。没有在本机安装或连接它们。

[Perfetto GPU 数据源](https://perfetto.dev/docs/data-sources/gpu)依赖具名的计数器生产者与设备专属描述符。[Android 的设备支持说明](https://developer.android.com/agi/supported-devices)也要求系统、驱动及硬件支持。[Android Performance Analyzer](https://developer.android.com/android-performance-analyzer/view/data) 的界面无法保证特定设备有 GPU 计数器。当前服务登记结果不支持直接配置该路径。即使将来出现可读 GPU 总线计数，也必须核对方向、单位、累计或速率、计数域、重置以及时钟覆盖。GPU 客户端字节数不等于全系统 DDR，缓存未命中数、换页数、GPU 工作时间与显存量也都不能换算为 DDR GB/s。没有验证时将该项记为缺测。

## 最小实验顺序和判据

1. **已有轨迹先复核。** 用 [boot_profile.py](../scripts/boot_profile.py) 检查身份、时钟、有效时间段和 session，沿用每个事件各自的分母。按同一轮 VFS3、VFS4 的观测边界区分挂载与世界加载。采样窗口跨边界则单列。不要再重复菜单双事件能力测试。
2. **量化统计适配器开销。** [私有 ProfileStats 适配器](FEX_PROFILE_STATS.md)已通过一次自有线程探针。比较原 DLL、带适配器但关闭输出、同一 DLL 打开输出三组，核对结果、线程创建与回收、计数是否单调以及额外耗时。计数发布失败、缺槽、epoch 不稳定、计时频率异常则拒绝对应结果。额外开销尚无三组对照，诊断轮不作正式计时。
3. **把编译量放回阶段。** 同一进程分别在 VFS3、VFS4 首见与世界加载地标附近取数字快照，记录每次读数的前后时钟界，用 [profile_stats_delta.py](../scripts/profile_stats_delta.py) 核对样本身份与差分。累计量用末值减初值，保留全线程与已确认 Windows 主线程两列。只有存在可靠双向线程映射时才与 Android 主线程 CPU 对照。否则并列报告，禁止直接相除。若需要区分完成量与尝试量，使用已有统计构建的 JitCompleted，明确标注独立运行，不能把两轮相减。先比较尝试数与运行时间是否一起变化，再决定是否值得进一步测公开译码、IR、寄存器分配与后端的分段成本。
4. **世界加载窗口单测直接回收。** 下列片段已通过独立空载检查，不能直接替换常规配置。先保留调度作阳性对照。若系统不识别某个字段，分开检查，不改系统设置。若只得到空窗口，区分事件不可用、确实没有发生和采集丢失。只有目标线程存在完整回收事件时才能量化该项。

```protobuf
duration_ms: 4000
buffers { size_kb: 8192 fill_policy: RING_BUFFER }
data_sources { config {
  name: "linux.ftrace"
  ftrace_config {
    ftrace_events: "sched/sched_switch"
    ftrace_events: "sched/sched_waking"
    ftrace_events: "vmscan/mm_vmscan_direct_reclaim_begin"
    ftrace_events: "vmscan/mm_vmscan_direct_reclaim_end"
    compact_sched { enabled: true }
  }
} }
data_sources { config {
  name: "linux.sys_stats"
  sys_stats_config {
    psi_period_ms: 250
    cpufreq_period_ms: 250
    devfreq_period_ms: 250
  }
} }
```

检查各轨道有无多点覆盖、调度有效跨度、配置错误以及缓冲丢失。若原生事件已被解析成线程切片，优先从切片读取，避免和原始事件重复计数。设备安全属性、构建与进程身份不匹配时不接纳该轮。新增诊断轮不能替代关闭探针的完整启动计时。所有原始文件只留在本地私有构建目录，输出限定为数值与公开组件类别。

## 空载实测与下一步

### 无 Wine 时的 Perfetto 轨迹

设备端在空闲、无 Wine 进程的条件下，用上方四秒配置生成 `build/window/idle-vmscan.pftrace`。采集前后检查 `security.perf_harden` 均为 1。配置与 `build/window/idle-vmscan.pbtxt` 逐字节一致。轨迹共 2,774,625 字节，SHA-256 为 `8dca42fa9bc77917eb4fb354a865b719eb73ad94c208795225b410c9e60e4f3d`。以下为 Trace Processor v59.1 的离线汇总，无应用级耗时结论。

| 检查项 | 结果 | 解释 |
| --- | --- | --- |
| 调度与唤醒 | 8 核、183,335 次 sched_switch、97,692 次 sched_waking，调度及轨迹跨度均为 3.987466 秒 | 系统全局的调度记录可用 |
| CPU 频率 | 8 轨各 17 点。CPU0–5 均为 1900800，CPU6–7 的范围为 768000–1132800 | 这是轮询得到的频率读数，表内保留原值。采样间的变化和各核驻留时间未知 |
| PSI | cpu、io、mem 各有 some 与 full，两类内存压力累计值在本窗口内均未变化。cpu.some、io.some 与 io.full 均发生变化 | shell 不能直接读取 pressure 文件时，系统采集服务仍能提供 PSI。轨道单位列为空，不用原始数值推导百分比 |
| 计数轨道覆盖 | 14 条轨道各覆盖 3.813645 秒，相邻点最大间隔 250.784 毫秒 | 与调度对照时只使用两者交集，不能把末次读数延展至四秒 |
| devfreq | 计数轨道只有 8 条 cpu_frequency 与 6 条 psi，未见 devfreq | 配置被接受，但本窗口没有设备频率证据，DDR 带宽仍缺测 |
| 直接回收 | 原始 begin、end 均为 0，名称含 reclaim 的解析切片也为 0 | 无法区分本窗口未触发回收与事件未暴露，不能据此将负载下的直接回收记为零 |
| 质量 | ftrace_setup_errors、两种 CPU overrun 增量、缓冲覆盖字节与块数、psi_unknown_resource 均为 0。没有非零的非 info 统计 | 没有发现这些错误或丢失迹象，仍需负载下的阳性事件验证 |

**下次优先利用自然出现的世界加载内存压力。** 继续采集既有的换页、大缺页及可用内存，保留 PSI、逐核频率、调度和 vmscan 两个端点，核对同轮进程与采样时钟。若需要控制开销，可省去本次未出数的 devfreq。先看全系统是否出现回收配对，再限定到已确认的目标线程并计算与调度状态的交集。若系统压力或换页明显上升但仍无完整配对，直接回收耗时继续标为缺测。若全系统已有完整事件而目标线程没有，只报告该线程在有效窗口内未观测到事件。无需人为制造内存压力。

在仓库根目录使用以下离线查询复算，原始轨迹保留在本机。

```bash
trace_processor query --format csv build/window/idle-vmscan.pftrace "$(cat <<'SQL'
SELECT count(*) AS sched_rows, count(distinct cpu) AS cpus,
       round((max(ts)-min(ts))/1e9,6) AS sched_s,
       round((trace_end()-trace_start())/1e9,6) AS trace_s
FROM sched;
SELECT sum(name='sched_switch') AS switches, sum(name='sched_waking') AS waking,
       sum(name='mm_vmscan_direct_reclaim_begin') AS begins,
       sum(name='mm_vmscan_direct_reclaim_end') AS ends,
       (SELECT count(*) FROM slice WHERE lower(name) GLOB '*reclaim*') AS reclaim_slices
FROM ftrace_event;
SELECT type,count(*) AS tracks FROM counter_track GROUP BY type;
WITH p AS (
  SELECT t.id, t.type, t.name, t.unit, f.cpu, c.ts, c.value,
         c.ts-lag(c.ts) OVER (PARTITION BY t.id ORDER BY c.ts) AS gap
  FROM counter c JOIN counter_track t ON t.id=c.track_id
  LEFT JOIN cpu_counter_track f ON f.id=t.id
  WHERE t.type IN ('cpu_frequency','psi') OR t.type GLOB '*devfreq*'
)
SELECT type,name,cpu,unit,count(*) AS n,
       round((max(ts)-min(ts))/1e9,6) AS span_s,
       round(max(gap)/1e6,3) AS max_gap_ms,min(value),max(value),
       max(value)-min(value) AS range_raw
FROM p GROUP BY id ORDER BY type,name,cpu;
SELECT name,sum(value) AS n FROM stats
WHERE name IN ('ftrace_setup_errors','ftrace_cpu_overrun_delta',
               'ftrace_cpu_commit_overrun_delta','traced_buf_bytes_overwritten',
               'traced_buf_chunks_overwritten','psi_unknown_resource')
   OR (severity!='info' AND value!=0)
GROUP BY name;
SQL
)"
```

### 自有工作线程探针

`build/full/worker-profile-stats-095658.log` 是另一轮自有工作负载。它和空载轨迹没有共同时间线。[探针控制器](../scripts/fex_collect_probe.py) 在 `mode=profile-stats` 时分别检查线程结果和统计文件。日志字段 `enabled=false` 表示未运行 exit 回收模式，ProfileStats 由独立分支启用。该分支要求退役数不低于已核对的工作线程数、无丢弃注册、JIT 尝试与计时均非零，否则拒绝输出。

| 读数 | 结果 |
| --- | --- |
| 工作线程 | 12 批 × 4 线程，每线程 16,384 步，48 份算术结果全部通过 |
| 统计槽生命周期 | 开始 49，退役 48，存活 1。满足 49 − 48 = 1 |
| 编译计数 | 28 次 JIT 尝试，磁盘命中 0，磁盘未命中 28。不能据此认定完成了 28 次后端编译 |
| 计时 | 频率 19,200,000 Hz，累计 JIT 计时 385,297 ticks，换算约 20.067552 毫秒。工作测试自身耗时 30.2192 毫秒 |

这次结果验证了私有适配器能够在目标 Wine 环境发布并读回统计量，含已退役线程的汇总。累计 JIT 读数横跨线程，计时范围还包含查找与等待，不能用这两项相除估算 CPU 占比。单次开启统计的结果也不能估算开销。后续优先做同一工作负载的开关对照，再做启动阶段的快照差分。若快照间同时存在注册和退役且无法排除 Windows TID 复用，只报告可靠的进程汇总。
