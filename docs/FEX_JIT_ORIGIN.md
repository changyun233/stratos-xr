# ARM64EC JIT 编译归属观测

既有 ProfileStats 和 cause 归档记录线程耗时及进程总计。它们没有按加载映像标记每次成功编译。独立的 `jit-origin` 构建复用运行时已解析的加载器归属，在每次成功编译后按主 EXE、其他 PE 映像和未知归属累加计数。游戏启动数据由独立的授权设备轮采集。

## 构建与自编验收

```bash
JOBS=6 scripts/build-window-fex.sh jit-origin
python3 -B -m unittest discover -s tests -p 'test_jit_origin.py'
tests/test-jit-origin-host.sh build/jit-origin-REPLACE build/foc-wine-REPLACE
```

测试使用 `scripts/build-foc-wine.sh` 的隔离 ARM64 Wine。初次构建先按 [FOC 构建准备](AOT_FOC.md) 准备 FEX 树、llvm-mingw 工具链和 ARM64 Linux Wine。历史证据链接位于本地忽略的 `build/`，新工作区所需源码与生成步骤在仓库内，不能直接使用旧试验目录名。它从 [同一份自编源码](../tools/aot/jit_origin_probe.c) 构建 x64 主程序和 x64 DLL，运行同一计算的主程序和 DLL 两条路径，核对其他映像的编译增量。另测默认关闭、放宽 TSO 后拒绝采集、已有输出不被覆盖、实时快照及 Wine 正常退出后的最终标记。测试在独立 Wine 前缀运行，输出位于本机 `build/jit-origin-host.*`。主程序专用路径记录 8 个其他映像单元，调用自编 DLL 后为 10 个。另一自编同源探针在同步启动旧 ProfileStats 与 private exec-pages 时生成 64 KiB 旧档，按 `oryon-10x` 解出原有计数。两次独立干净构建的 DLL 字节一致。[诊断补丁](../patches/fex/window-jit-origin.patch)

## 设备接口与阶段快照

在真实游戏前，可在获准且空闲的 B3110 上运行同一自编 EXE 与 DLL。设备探针使用独立私有前缀，无需替换已安装 Direct FEX。启动前确认 `ANDROID_SERIAL`，输入使用宿主验过摘要的 PE 配对，输出传入一个新本地目录。

```bash
python3 -B -m scripts.run_jit_origin_probe_device \
  build/jit-origin-REPLACE/fexbuild/Bin/libarm64ecfex.dll \
  build/jit-origin-host.REPLACE build/jit-origin-device-NEW
```

探针默认走自编 DLL 路径，另用 `--exe-only` 和新目录独立走主 EXE 路径。每个阶段保存设备原始热状态与频率上限。普通热状态 0–3 可继续，系统临界及更高级别停止。通过条件包括正常 PE 返回、两个档案的相同 Wine PID 和计数器频率、主 EXE 与其他映像单元非空、原注册表摘要与已停止及清理的试验前缀。这是功能验收，不纳入此前受控 FOC 微基准。

B3110 独立设备验收的主程序模式记录主 EXE 2、其他映像 8、未知 0，DLL 模式记录主 EXE 1、其他映像 10、未知 0。两次均有 19.2 MHz 的独立 4 KiB 终态与 64 KiB 原版计数档，分别核对同一 Wine PID；三个原注册表摘要、Wine 停止及试验目录清理通过。 [设备自编验收归档](../build/jit-origin-device-probe.1y2ZZhsj)

使用独立、空闲的 xuser-4 试验或已授权的 xuser-4 捕获后回滚流程。部署前核对诊断 DLL 摘要，保留当前 DLL 及启动配置以便恢复。启动配置显式设置下列变量，并为本轮保留新的输出文件。诊断还要求 Wine ARM64EC，进程名匹配 `FlightSimulator2024.exe` 或自编的 `focprobe.exe`、`StratosFexProfileProbe.exe`。

```text
STRATOS_FEX_JIT_ORIGIN=1
FEX_TSOENABLED=1
FEX_VECTORTSOENABLED=1
FEX_MEMCPYSETTSOENABLED=1
FEX_HALFBARRIERTSOENABLED=0
FEX_ENABLECODECACHINGWIP=0
FEX_DISKCACHE=0
```

诊断独占创建 `C:\stratos-xr\window-jit-origin-v1.bin`。文件大小 4,096 字节，签名为 `STFXORG1`，有效格式为 288 字节。文件只包含 Wine PID、计数器频率、采集状态和分类聚合。分类依据是加载器 PEB 记录的主映像基址与 FEX 已查询的映射归属。运行中使用内部地址完成比较，地址、映像名称、模块路径和程序内容均无对应输出字段。

设备采集用 `scripts.jit_origin_trial capture` 对每个阶段做两次独立的 4 KiB 读取，两份完全相同且无活跃计数写入时，保留一个原始文件和含摘要、身份、时钟区间的 JSON。首次稳定为 `first.bin`，确认达到 VFS 第三组为 `vfs3.bin`，第四组为 `vfs4.bin`，成功触发 Start 为 `start.bin`，可交互菜单为 `menu.bin`。实际未观察到的里程碑保留为空缺。阶段名称依赖操作员在相应时点调用采集，读取间隔属于观测误差。

正常退出回调封闭写入，已进入聚合的线程完成后发布最终标记。使用 `scripts.jit_origin_trial archive` 并传入同一轮的 `--boot` 与 `--last-live` 后，可将 `final.bin` 绑定到最后一个实时快照和退出归档钟区。正常退出还独立归档旧 ProfileStats。Steam 的 `shutdown-complete=1` 只证明同步及关闭流程已完成，游戏的正常退出通过同一 Wine PID 的进程句柄取得退出码 0 另行验证。若终止前未发布最终标记、无法验证退出码，或缺少同轮终态绑定，按最后一次稳定实时快照分析。

世界加载中收到关闭请求时，`ExitApp=true` 只标记请求已进入游戏。VFS 进度、窗口状态和进程计数可说明进程仍活动，公开资料没有给出可验证的退出进度百分比或等待上限。有可交互主菜单时，可用游戏内退出入口。Steam 在会话结束后同步，游戏退出、轻量客户端的关闭标记及 Wine 空闲需要分别确认。若只取得最后一次实时快照，保留可核对的已完成阶段与等待状态。 [Steamworks Cloud 行为](https://partner.steamgames.com/doc/features/cloud) · [Steam Cloud 排错](https://help.steampowered.com/en/faqs/view/68D2-35AB-09A9-7678) · [MSFS 菜单退出的用户个案](https://forums.flightsimulator.com/t/msfs-2024-freezes-when-quitting-to-desktop/725222?page=2)

```bash
python3 -B -m scripts.jit_origin live-first.bin --pid "$wine_pid" --confirm live-second.bin
python3 -B -m scripts.jit_origin final.bin --pid "$wine_pid"
python3 -B -m scripts.jit_origin_stages build/jit-origin-GAME-TRIAL
```

离线阶段复算核验原始文件 SHA-256、Wine PID、Android PID 与启动 tick、游戏构建、诊断 DLL 摘要、时钟频率和累积计数。前一阶段缺失时，将当前累计量与最近已观测的阶段相减，并标注缺失阶段。每段输出观测区间下限和上限，以及主 EXE、其他映像、未知归属、主 EXE 候选上界的单位数、宿主字节和编译累计秒数。首段从 Android 进程创建时钟区间起算。终态的最早时间优先使用关闭请求之前的同轮 `exit-mark` 记录。若没有关闭前记录，则绑定最后一次实时快照的读后时钟，末段最短墙钟差可以为零。两种情况下，最长差均包括退出与归档延迟。

## 指标口径

| 字段 | 含义 |
| --- | --- |
| `units` | 正常编译并注册的单元，以及专门单步路径成功返回的单元。内存映射命中、磁盘安装、失败和编译竞争的未获胜返回不加计。 |
| `guest_span_bytes` | 各成功单元在 FEX 已有元数据中的来宾字节跨度之和。 |
| `host_bytes` | 各成功单元的已生成宿主代码缓冲字节之和。 |
| `compile_ticks` | 成功单元最终一次 `CompileCode` 调用的硬件计数器差值之和，包含该调用的前端、优化及后端工作。此前查找、舍弃的 SMC 重试、注册及进程其他耗时处于这段计时之外。 |
| 四类排除 | 执行断点、数据观察点、trap 或专门单步，以及未能归档的其他条件。其他条件含 SMC 重编、无正常来宾跨度跟踪或缺少已知映像身份。各单元只进入一类排除。 |
| `unguarded_host_bytes` 与 `unguarded_compile_ticks` | 未落入这些排除条目的成功单元的宿主字节和计时。主 EXE 的单位数、宿主字节和计时作为候选上界。 |

上述值按编译单元重复累计，允许同一个来宾入口在失效后再次编译。字节跨度也可重叠。线程计时可相互重叠，将 ticks 除以文件中的频率只得到编译调用的累计秒数。阶段墙钟来自采集时间区间。对同一 PID 的稳定快照相减，可取得两个观测点之间的归属增量。

候选上界只反映本轮成功 JIT 中未落入已观测排除条件的主 EXE 部分。现有 FEX CodeMap 编写器只从无活跃调试断点且归属有文件身份的常规编译路径追加记录。不能从候选汇总恢复训练地址，也不能以候选单元计数代替独立入口数。实际 FOC 生成还要单独核对正常关闭后的 CodeMap、离线解码、PE 重定位、映像与配置匹配，并以重放时的安装和回退为准。[离线训练与回放验收](AOT_FOC.md)

## 与旧 ProfileStats 对照

两个记录都使用硬件虚拟计数器。旧 64 KiB 档的 `jit_ticks` 从常规 `CompileBlock` 函数入口附近开始累计，含缓存查询、锁等待、编译、丢弃重试和注册。旧 `jit_attempt` 在调用 `CompileCode` 前增加，包含后来失败、丢弃的 SMC 重试和线程竞争中的尝试。专用单步分流位于旧 `CompileBlock` 计时作用域之前。归属档只计最终成功的 `CompileCode` 调用，另包含成功的专用单步，并把后者排除出候选。两个作用域受同一硬件计数频率约束，各线程可同时累计。

阶段结果只用归属档的同口径分母，报告候选在该段完成单元与编译 ticks 中的比例。最终同轮有绑定的 `final.profile.bin` 时，另外并排比较旧尝试次数、`CompileBlock` 累计秒数和归属档的完成量。两个分母口径分别显示。旧档若曾丢失线程槽，省略以旧档为分母的比例。候选累计秒数除以旧累计秒数只描述已观测的计时预算，收益仍需要实际安装、回退与墙钟对照。

QEMU/Wine 自编同 PID 验证中，旧档记录 11 次尝试、16.871 ms 的 `CompileBlock` 累计，归属档记录 11 个成功单元、12.676 ms 的 `CompileCode` 累计。主 EXE 未守卫候选 1 个、1,744 宿主字节和 6.701 ms，约占本轮归属编译 ticks 的 52.9%，及旧档 `CompileBlock` ticks 的 39.7%。这一对数字只用于交叉检查计时口径。[自编验证归档](../build/jit-origin-host.TN3drhAt)

## 原版启动对照的 FEX 计数

独立原版设备轮 ③ 使用原有 `oryon-10x` ProfileStats。复算核对同一 Android PID 和进程启动 tick、Wine PID、游戏构建、`CLOCK_BOOTTIME` 区间、每份 64 KiB 归档摘要和 19.2 MHz FEX 计数器频率。各端点均无丢失线程槽。进程缺页范围用每对 FEX 观测区间外最近的同身份进程计数包围，保留端点采样误差。

| 区间 | 墙钟界限（秒） | `CompileBlock` 累计（秒） | JIT 尝试 | 后端生成字节 | 局部失效 | 新私有／共享代码缓冲 | 全量缓冲回收 | 进程 minor faults 界限 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 首次稳定 → VFS3 | 34.190–34.980 | 9.390 | 35,776 | 24,844,672 | 22 | 1／0 | 1 | 5,732,741–7,633,431 |
| VFS3 → VFS4 | 100.400–100.880 | 16.230 | 25,651 | 16,857,632 | 140 | 0／0 | 0 | 18,506,933–20,602,587 |
| VFS4 → 关闭请求后仍存活的快照 | 459.410–459.970 | 20.607 | 73,492 | 89,891,056 | 0 | 0／1 | 1 | 20,926,360–21,873,218 |

VFS3 和 VFS4 的 FEX 读取分别落在进程创建最早时刻后的 108.460–108.700 秒和 209.100–209.340 秒。这一约 100 秒区间的进程 major faults 界限为 15,590–15,909。 关闭请求后仍存活的快照涵盖世界加载及部分退出等待，不能细分各自的 FEX 增量。该样本达到读取时仍没有游戏正常退出证据，异常结束时归档的文件未用于计算末段。单个 VFS4 跟踪窗口的计数范围较窄，应按自己的时间范围解释。

首次稳定至 VFS3 的一次私有缓冲分配记录 64 MiB 容量，并有一次私有缓冲满触发的回收。VFS3 至 VFS4 的 minor faults 更多，同段仍有局部失效和代码生成，新增代码缓冲和全量缓冲回收均为零。各段自修改代码计数均无增量，普通磁盘缓存命中为零。代码缓冲容量是分配计数，后端生成字节是累计输出，局部失效是调用结果。进程缺页计数覆盖整个进程，现有采样缺少故障地址与对应映射，局部失效、持续写入既有代码缓冲和其他进程内工作各自贡献仍未知。 [原版设备轮阶段归档](../build/direct-game-stock.f1lfPpsW)

Wine 10.7 合并了条件启用的内核异步写监视。补丁作者报告另一款游戏的 .NET 写监视曾造成慢加载，加入补丁后该游戏测得约 1.5–2 秒，原路径约 6–8 秒。这里提取并核对的 Proton 11 Android WCP 自带 `ntdll.so` 包含 `Kernel writewatches are not supported on Android`。这个结果确认当前包不能直接套用该 Linux 优化的收益。现有 ③ 归档也没有逐映射观测，无法判断 MSFS 是否在这个区间反复使用 `MEM_WRITE_WATCH`。 [Wine 10.7 公告](https://www.winehq.org/news/2025050201) · [Wine 合并请求](https://gitlab.winehq.org/wine/wine/-/merge_requests/7871) · [原作者测量摘录](https://www.gamingonlinux.com/2025/05/wine-10-7-released-with-an-interesting-loading-time-performance-improvement/) · [Linux 页表接口](https://kernel.org/doc/html/latest/admin-guide/mm/pagemap.html)

FEX 已公开记录 ARM64EC 自修改代码的页权限变更行为。③ 的 FEX `smc` 只计归入 RWX 写陷阱的事件，两个区间都没有观测到此计数增长。Wine 进程仍加载 `map_merge_shim`，该实现合并相邻匿名映射以控制 VMA 数量。DXVK 的可映射内存分池、vkd3d-proton 的驱动流水线缓存、Android Codec2 的 DMA-BUF 堆或 gralloc 则对应其他映射和缓存路径。公开记录没有给出这些机制在同等 Android 运行栈上的逐映射缺页对照。 [FEX ARM64EC 页权限记录](https://github.com/FEX-Emu/FEX/issues/6023) · [DXVK 分配器](https://github.com/doitsujin/dxvk/blob/master/src/dxvk/dxvk_memory.cpp) · [vkd3d-proton 驱动缓存](https://github.com/HansKristian-Work/vkd3d-proton/blob/master/README.md#shader-caching) · [AOSP Codec2 分配器接口](https://android.googlesource.com/platform/frameworks/av/+/70d2b4a5142ec57b7a5dd0445b02cccd9159a735/media/codec2/vndk/include/C2PlatformSupport.h)

## 实际游戏的编译归属

设备轮 ④ 使用 Steam Win32 版、严格 TSO、关闭普通磁盘缓存及 WIP 缓存。每行使用同次启动的稳定归档相减。数据列为成功单元数、宿主代码生成字节、累计 `CompileCode` 秒数。每个单元可因失效而重复出现。主候选保留已观测守卫条件以外的成功主 EXE 编译。 [设备轮原始归档](../build/direct-game-origin.I8DsC3mb)

| 区间 | 主 EXE 候选 | 主 EXE 全部 | 其他 PE 映像 | 未知 | 主 EXE 执行守卫排除 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 进程创建 → 首次稳定 | 187 / 46,384 / 0.002 | 187 / 46,384 / 0.002 | 3,893 / 4,545,544 / 0.148 | 0 / 0 / 0 | 0 |
| 首次稳定 → VFS3 | 37,241 / 30,974,096 / 2.880 | 71,509 / 66,772,256 / 5.768 | 56,476 / 57,527,440 / 5.883 | 3 / 976 / 0.000102 | 34,268 |
| VFS3 → VFS4 | 6,784 / 7,712,336 / 1.121 | 36,951 / 21,889,440 / 2.166 | 1,440 / 982,256 / 0.103 | 0 / 0 / 0 | 30,167 |

首次稳定快照落在进程创建后 5.600–5.770 秒，后两段观测间隔分别为 88.420–88.780 和 113.850–114.270 秒。至 VFS4，主 EXE 的 108,647 个成功编译单元中，有 64,435 个触及执行守卫。主 EXE 候选 44,212 个、38,732,816 宿主字节、4.003 累计编译秒，约占这三段全部归属编译时间的 28.45%。VFS3 至 VFS4 的候选虽占该区间归属编译时间 49.40%，累计只有 1.121 秒，需与候选的绝对时间一起解释。

另有一份候选仍在运行的独立实时快照。取得时为进程创建后的 382.000–382.200 秒，距 VFS4 快照 173.550–173.960 秒。该段主 EXE 候选为 17,775 个、22,672,944 字节、2.560 累计秒。累计至该快照为 61,987 个、61,405,760 字节、6.563 累计秒，占所有归属编译时间 22.162 秒的 29.61%。该快照只记录当时运行状态，Start、菜单和正常退出各自保留独立证据。 [额外实时快照](../build/direct-game-origin.I8DsC3mb/separate/late.bin)

④ 在 VFS3 和 VFS4 只保留了同时点的归属档。③ 的 16.230 累计秒为另一次启动的 `CompileBlock`，④ 同段约 2.269 秒为成功单元的 `CompileCode`，两数相减不能衡量改动收益。旧计时从前置 ARM64EC 工作队列、共享代码失效锁、L2/L3 查找和缓存查询之前开始；还可能包含竞争中作废的 IR、来宾代码页保护重试和运行时映射注册。旧 `cache_miss` 在未从 L1 直接返回的路径累加，包括 L2/L3 命中。③ 同段 1,676,505 次该计数对应的独立读写锁获取累计约 0.187 和 0.017 秒，磁盘缓存查找约 0.031 秒。锁计数不限于同一个父作用域，不能当作等式项扣除。

可进一步在同一 PID 和同一阶段分开计量前置队列、代码失效锁等待、查询命中层、丢弃编译与页保护/注册。单独保存各阶段的次数及累计时间，即可区分可能由主程序预编译替换的工作和即使有缓存仍会发生的工作。 [旧计数器定义与读取](FEX_PROFILE_STATS.md) · [原版同段复算](../build/direct-game-stock.f1lfPpsW/fex-phase-initial.jsonl)

结束请求前有一对同进程实时归档。归属档在进程创建后 859.480–859.670 秒读取，旧档在 860.010–860.210 秒读取，两次读取时刻相差 0.350–0.720 秒。两份摘要与同一 Wine PID、Android 进程身份及 19.2 MHz 时钟均相符。旧线程槽 epoch 校验通过，记录了 100 个活跃槽、零丢失槽。旧档累计 245,804 次尝试和 73.430 个 `CompileBlock` 秒。归属档累计 243,606 个成功单元和 22.373 个 `CompileCode` 秒。其中主 EXE 未守卫候选 62,449 个、61,861,984 宿主字节、6.635 累计秒，约占归属档的 29.66%，占后一次旧档计时预算约 9.04%。两种计时的读数相差约 51.06 累计秒，这只是含时钟间隔的待分解量级。归属单位、尝试、累计编译秒和实际启动墙钟应各自解释。 [配对实时预算](../build/direct-game-origin.I8DsC3mb/separate/preclose-budget.json)

设备轮 ④ 在约 847 秒的 UI 观测仍未确认 Start 或菜单。之后对已核对的进程发出正常关闭请求，从同一 Wine 进程句柄取得退出码 0。轻量客户端确认同步完成并回到 Wine 空闲。两次退出后的归属文件内容相同，但 `finalized=0`、`gate=0`，标准阶段复算因此拒绝终态。本轮保留此前的实时配对，未据此计分最后一段。原 DLL 与快捷方式已经恢复。 [退出后未终态归档](../build/direct-game-origin.I8DsC3mb/separate/after-close-origin.json)

当前 ARM64EC Wine 只在 `NtTerminateProcess` 的空句柄通知路径且能进入回调时调用 FEX `ProcessTerm`。`RtlExitUserProcess` 会先调用空句柄通知再进行进程关闭。直接以当前进程伪句柄调用 `TerminateProcess` 可使用非通知分支，从而解释为何某些进程以 0 退出也没有发布计数终态。这是一个可用自编 PE 验证的条件。④ 具体用了哪个路径仍未知，退出码也不能替代采集器的终态标记。 [Wine ARM64EC 通知路径](../external/Proton/wine/dlls/ntdll/signal_arm64ec.c) · [Wine 关闭实现](../external/Proton/wine/dlls/ntdll/loader.c)

## 独立 CompileBlock 分桶

`jit-scope` 是独立 ARM64EC 构建。它保留 `jit-origin` 与旧 ProfileStats 的原格式，另用显式 `STRATOS_FEX_JIT_SCOPE=1` 独占创建 4 KiB、`STFXSCP1` 的聚合页。常规构建没有新增插桩。诊断构建在开关关闭时不产出新文件。只开启本诊断时保持严格 TSO、关闭普通磁盘缓存与 WIP。

在常规 `CompileBlock` 入口，每个 FEX 线程持有自己的伪随机序列，使用高位选择约每 64 次调用中的一次。采中时读计时器并记录 8 个互斥桶：

| 桶 | 覆盖 |
| --- | --- |
| `precompile` | ARM64EC 前置工作，包括待处理跨进程模拟器工作。 |
| `invalidation_lock` | 进入信号延迟区及获取共享代码失效锁。 |
| `lookup` | 入口缓存查询、前端准备、映像识别与磁盘查找。 |
| `compile_kept` | 成功并随后注册的 `CompileCode` 调用。 |
| `compile_discarded` | 失败、竞争中丢弃的调用和因 SMC 重试作废的编译。 |
| `page_protection` | 来宾页关联和保护，包括触发 SMC 重试时的准备。 |
| `registration` | 缓存写相关路径和来宾入口注册。严格基线关闭磁盘与 WIP 缓存。 |
| `other` | 其余路径和退出处清理，包括诊断发生时的部分计时边界开销。 |

结果数按内存命中、磁盘命中、新代码编译、竞争中已有代码、失败分类。另记录编译尝试和 SMC 重试。输出仅含固定宽度聚合与 Wine PID。所有桶的实测 ticks 和结果数需要分别加总为总 ticks 和调用次数。按采样率加权的每桶时间估算同时给出近似标准误差，计算使用采样时长的平方和与独立伯努利近似。少于 32 次采样或平方和溢出时省略标准误差。各桶共享一次调用的采样事件，误差相关，不能直接累计。宿主及一次性自编设备预检可用全量采样检查计数一致性。

Linux/QEMU 自编 4,097 入口探针在三轮轮换中实际抽到 54、69、58 次，估算全范围 0.228–0.292 累计秒；全量测得 0.272–0.273 累计秒。Wine 客户端墙钟中位分别是关闭约 455.5 ms、1/64 约 453.9 ms、全量约 455.7 ms，关闭组首轮约 575.1 ms。小样本的宿主抖动足以覆盖中位差。AArch64 QEMU 同 `isb; mrs CNTVCT_EL0` 的百万次循环得到每次 35–36 ns，含循环开销。采中一次调用约 10 次读钟，因此微秒级短路径仍可能受影响。采样将额外读钟和统计写入限制在选中的约 1/64 调用。这些值只来自宿主，B3110 的计时扰动尚待实测。 [隔离宿主数据](../build/jit-origin-host.WwpKLN6B/scope-large.json)

另一个自编小探针的全量分桶累计 17.015 ms、旧档同期累计 17.307 ms，两者都是同 Wine PID 的 12 次编译尝试。前者包括保留编译 12.804 ms、查询 2.530 ms、保护 0.429 ms、注册 0.930 ms，其余见原档。用 `ExitProcess(0)` 可同时取得两个 4 KiB 终态。以 `TerminateProcess(GetCurrentProcess(), 0)` 退出的自编变体同样返回 0，但两份计数页仍处于 live 状态，严格终态读取拒绝。 [宿主退出与分桶数据](../build/jit-origin-host.WwpKLN6B)

```bash
JOBS=6 scripts/build-window-fex.sh jit-scope
tests/test-jit-origin-host.sh build/jit-scope-12ELcIbt build/foc-wine-REPLACE --scope
python3 -B -m scripts.jit_scope capture.bin --confirm confirmation.bin
```

`jit-scope` 目前仅通过宿主 QEMU/Wine 和本地协议/回滚测试。此变体尚未在 B3110 部署或运行。现有真实游戏结果来自上文的 `jit-origin`。设备入口留待独立授权。先用隔离自编前缀运行同一个 EXE/DLL 并验证三份实际计数档，同时核对原注册表和清理。

```bash
python3 -B -m scripts.run_jit_origin_probe_device \
  build/jit-scope-12ELcIbt/fexbuild/Bin/libarm64ecfex.dll \
  build/jit-origin-host.TN3drhAt build/jit-scope-probe-NEW --scope
```

获准的 Direct 轮以原 `oryon-10x` 摘要、独立 `jit-scope` 备份目录和显式候选 SHA 启动。相比 ④，只增加分桶与 1/64 采样密度。运行时核验范围包括 Android PID 和启动 tick、Wine PID、候选 SHA、严格环境、三个计数映射及同一时频。每个候选里程碑保留两次一致 reads 的原始矢量数据和其时钟外包区间；旧 64 KiB 页另检查线程 epoch。三个数据在同一个外包区间读取，文件之间仍有读取间隔。终态归档要求同 PID 退出码 0、Steam 同步、Wine 空闲及两个 4 KiB 文件均已标记 final。若缺任何一个终态标记，保留最后稳定实时快照并按独立恢复命令恢复。恢复会另存这轮尚未归档的计数页，已存档的 ④ 数据保留原位置。

```bash
python3 -B -m scripts.jit_scope_trial stage build/jit-scope-12ELcIbt/fexbuild/Bin/libarm64ecfex.dll
python3 -B scripts/xr_direct.py --game-webview --jit-scope
python3 -B -m scripts.jit_scope_trial capture "$boot_json" "$wine_pid" "$stage_bin"
python3 -B -m scripts.jit_scope_trial archive "$boot_json" "$wine_pid" "$final_bin" \
  --last-live "$last_live_json" --close-proof "$close_proof"
# 若终态未通过，正常关闭与同步后走受管恢复，随后按旧档流程独立归档
python3 -B -m scripts.jit_scope_trial restore
```
