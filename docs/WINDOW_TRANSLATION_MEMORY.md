# 调试容器的翻译内存快照

在已核对调试前缀的设备上，将 `GAME_PID` 设为 Android 游戏进程 PID。每次运行只采一次，不启动 Wine 客户端。

```sh
adb shell -T run-as com.winlator.cmod sh -s "$GAME_PID" \
  < tools/android/window-translation-memory.sh
```

输出为两张 TSV 表，按 Steam 主进程、Steam 网页辅助进程、指定游戏进程及合计分组。进程需属于应用 UID、符合调试启动路径，且在采样前后都能核对调试 Wine 前缀和创建 tick。输出只含固定角色与统计值。

- `memory` 汇总 PSS、匿名 PSS 和 SwapPss。当匿名 PSS 不可读时，匿名 RSS 单列为 `rss_anon_fallback_kib`。每项的 `*_samples` 是参与该项加总的进程数。缺值用 `-` 表示。
- `anon_exec` 将匿名可执行映射按 16380、32764、65532、131068 KiB 和其他大小分类，并汇总映射数量、大小、RSS、PSS、SwapPss。`trailing_guard_4k` 是相邻尾部可确认存在 4 KiB 匿名保护页的候选数。大小和保护页形状只能定位候选，无法单独确认分配者。文件支持的映射和 `[vdso]` 不纳入。
- 不同进程和 `smaps_rollup`、`smaps` 的读取时刻有间隔。比较 32/64 MiB 候选时，分别在相同加载里程碑记录 helper 数量、采样覆盖、匿名可执行候选的 PSS 与 SwapPss，以及整个应用进程组的 PSS。进程数或覆盖变化时，应同时保留覆盖差异。

本机用合成输入复核无须设备。

```sh
sh tools/android/window-translation-memory.sh --self-test
```

## WebHelper 单代代码缓冲对照

候选在 `lifetime` 版上叠加 [FEX 补丁](../patches/fex/jit-buffer-generation-limit.patch)。单代代码缓冲原本从 16 MiB 倍增至 128 MiB。独立配置只向 `AppOverrides.steamwebhelper.exe` 增加 `JITBufferMaxSizeMiB`，可选 32 或 64。游戏和 Steam 主进程保持默认。超出软目标的单个请求可使用原来的 128 MiB 上限。已有执行线程和信号处理仍可持有旧代，整个进程的总量可超过一代大小。

在现有并已获临时测试许可的独立副本内操作。等游戏、Steam 和 Wine 全部退出后，从已安装的 view 或 lifetime 基线切换。保留测试前的 vkd3d 日志。安装器会核对原库备份、view、lifetime 和候选构建。下例延续托盘、硬件解码和 GPU 色彩路径。

```sh
bash scripts/build-window-fex.sh helper64
python3 -B scripts/window_fex.py install-helper
python3 -B scripts/window_1080.py install --pace --wsi --helper-mib 32
python3 -B scripts/window_1080.py launch --pace --wsi --helper-mib 32 --steam-tray \
    --gpu-color --memory-trace --conversion-meta
```

比较另一档时，安装及启动的数值都改为 64。同一份已校验的 DLL 支持两档。每个目标使用各自独立的配置文件，保留原游戏磁盘缓存。确认游戏正常退出、云同步完成并关闭 Steam 和 Wine 后，用 `python3 -B scripts/window_fex.py install-lifetime` 恢复上一个回收版，或用 `restore-view` 恢复 view。两者均不覆盖最初保存的原库。

## FEX 缓存统计

[独立候选](../patches/fex/window-cache-stats.patch)沿用 lifetime 版，未采用 WebHelper 的缓冲目标。候选要求独立 DLL、指定游戏进程名和本次临时环境开关同时匹配。使用 Wine 的共享映射记录固定大小的整数计数，不写路径、块地址、缓存键或游戏内容。只有 4 KiB 数据页，44 项事件各有三列，分别对应未分类、已确定的文件映射和其他来源。启用诊断会增加原子操作，整轮用作定位开销。

```sh
bash scripts/build-window-fex.sh cache-stats
python3 -B scripts/window_fex.py install-cache-stats
python3 -B scripts/window_1080.py install --cache-stats --pace --wsi
python3 -B scripts/window_1080.py launch --cache-stats --pace --wsi --steam-tray \
    --gpu-color --memory-trace --conversion-meta
```

新构建若和固定 SHA-256 不符，不会替换 `build/cache-stats-current`。安装前核对原始库备份和候选。只有 Wine 空闲时才会在下次诊断前将已识别的旧统计页移入独立备份目录。旧文件无法验证时拒绝启动。每份快照要用实际 game PID 和本轮启动记录中的 start_ticks。取样先验证进程、映射及候选摘要。仅在同一进程、同一文件且计数单调时才比较差值。

```sh
python3 -B scripts/window_cache_stats.py --capture "$pid" "$ticks" > "$before"
# 在另一个加载里程碑再次采样
python3 -B scripts/window_cache_stats.py --capture "$pid" "$ticks" > "$after"
python3 -B scripts/window_cache_stats.py --delta "$before" "$after"
```

`HitInstalled` 统计已经成功安装的缓存块，`JitCompleted` 统计最终完成的编译。`PostIRRace` 表示生成 IR 后复查时另一线程已经编译完成。单次请求可以检查多个候选，写线程可以在取样后才完成。不要把候选拒绝次数等同于未命中的请求数。结束后正常关闭客户端和 Wine，在空闲容器执行 `python3 -B scripts/window_fex.py install-lifetime` 复原，再使用原来带 `--fex-lifetime` 的启动命令。

## 寄存器分配的离线对照

[可选的存储补丁](../patches/fex/ra-seen-storage.patch)只用于独立构建，没有纳入默认转译库。SSA 槽不超过 2048 个，并且每条已解码指令平均不超过 32 个槽时，用 2048 字节的固定数组记录逆向扫描是否已见操作数。其他输入保留位图。平均槽数只用作粗略的密度指标。

```sh
bash tests/test-fex-ra-seen.sh
SANITIZE=1 bash tests/test-fex-ra-seen.sh
```

测试需先准备 lifetime-current 对应 FEX 源码及编译数据库。两个构建各自通过 132 组真实 FEX IR 夹具。比较包括寄存器分配、最后使用标志和溢出计数。地址和未定义行为检查通过，进程跟踪受限时未运行 LeakSanitizer。七轮同核交替的宿主合成对照中，密集样本的完整分配步骤 CPU 时间中位变化约 −2.2% 到 −5.4%，仍走位图的部分对照也降低约 3%。暂时无法分离字节表贡献。ARM64EC 目标文件代码段增加 648 字节，每个实例增加 2 KiB。没有据此推算游戏载入速度。

## 通用链接索引分配统计

[统计版 FEX](../patches/fex/block-links-stats.patch)在原计数页偏移 2048 处扩展 96 字节，标准构建和缓存统计构建不启用。只在试验游戏进程中且两个统计开关同时开启时记录。原分配器、整表清除时机、代码缓存查找及调试行为保持原样。统计导致额外原子操作，启动速度应另用关闭统计的版本测量。

```sh
bash scripts/build-window-fex.sh link-stats
python3 -B scripts/window_fex.py install-link-stats
python3 -B scripts/window_1080.py install --link-stats --pace --wsi
python3 -B scripts/window_1080.py launch --link-stats --pace --wsi --steam-tray --gpu-color --conversion-meta
python3 -B scripts/window_cache_stats.py --capture-links "$pid" "$ticks" > "$before"
python3 -B scripts/window_cache_stats.py --capture-links "$pid" "$ticks" > "$after"
python3 -B scripts/window_cache_stats.py --delta "$before" "$after"
```

两次采集应分别在需要比较的阶段前后运行。每次采集均核对独立构建、环境开关、映射、PID 和进程启动时刻。计数器的读数彼此独立，若恰好有计数更新使校验失败，应重新采集。Clears 为整表清除数，NodesAtClear 为清除时仍在表内的节点数之和。UsedAdded 减 UsedRemoved 是仍存活分配器曾经申请的字节数。RetiredAdded 减 RetiredRemoved 只含其中因整表清除已被丢弃的部分，包括清表前已经逐个删除的节点。历史峰值属于整个进程。以上均不包含分配器空闲空间，不能换算成物理常驻量。恢复流程与缓存统计相同。

## ARM64EC 一级查找表的预留范围

默认 FEX 2610 关闭二级查找，但会把两段二级表与一级表一同预留。64 GiB 的来宾地址范围对应 128 MiB 的页表头、128 MiB 的二级表存储、16 MiB 的一级表。Wine 环境中，FEX 的 OvercommitTracker 从 AllocationBase 重新提交至缺页时所查内存区间的末端。原布局将一级表放在末段。预留的 272 MiB 和物理内存占用是不同的量。

[独立候选](../patches/fex/arm64ec-l1-reservation.patch)只在 Windows ARM64EC 已关闭二级查找时省略不用的两段预留，保留完整的 16 MiB 一级表、掩码更新、锁、查找和失效规则。向线程帧提供的二级表指针置零。登记、释放和清空使用实际保留区。未改变缺页处理、调试寄存器或磁盘缓存。VirtualQuery 所见的区域及系统收到的内存通知地址和长度会随布局调整。

```sh
bash tests/fex-layout/test-layout.sh
bash scripts/build-window-fex.sh l1-layout
python3 -B scripts/window_fex.py install-l1-layout
python3 -B scripts/window_1080.py install --l1-layout --pace --wsi
python3 -B scripts/window_1080.py launch --l1-layout --pace --wsi --steam-tray --gpu-color --conversion-meta
```

主机测试直接编译两版 LookupCache，使用平台替身检查 16 组条件，包括二级缓存、固定与动态一级表、索引冲突、缓存失效、换代与析构。WOW64 与 Linux 以不同编译条件覆盖，未模拟实际 Wine CPU 时间。候选只限独立测试，正常关闭并同步后在空闲容器执行 `python3 -B scripts/window_fex.py install-lifetime` 并配合 `--fex-lifetime` 恢复对照版本。

## FEX 自退出的延迟归还对照

这个 [独立候选](../patches/fex/rpmalloc-exit-collect.patch) 基于 lifetime。只在 Wine 正常线程退出回调中，由线程自己处理已经发布给其 rpmalloc 堆的跨线程释放。只接管原来满页的待归还链表，仍由现有分配器判断何时整页空闲并 decommit。回调需要 Wine 已启用的系统调用重入保护，执行点在线程表锁释放后且线程状态仍有效。日常的 `rpmalloc_thread_collect()` 保持原有行为。运行时精确匹配 `FlightSimulator2024.exe` 或自有 `StratosFexCollectProbe.exe`，ASCII 大小写不敏感。未匹配的进程、远程终止、进程强杀和一直存活的线程不参与这项回收。

```bash
bash scripts/build-window-fex.sh collect
python3 -B scripts/window_fex.py install-collect
python3 -B scripts/window_1080.py install --fex-collect control --pace --wsi
python3 -B scripts/window_1080.py launch --fex-collect control --pace --wsi --steam-tray --gpu-color --conversion-meta
```

两轮使用同一份已校验的 DLL 和同一组其他启动选项。第二轮仅将 `--fex-collect control` 改为 `--fex-collect exit`，无需重装 DLL。选择只在本轮快捷方式中把 `FEX_RPMALLOC_EXIT_COLLECT` 设置为 `0` 或 `1`。安装命令检查 DLL 和环境，保存的普通快捷方式及 FEX view 配置保持原样。省略开关或使用其他环境值时不建立统计页。预先存在该覆盖及与其他 FEX 构建选项组合会报错。构建仅在 SHA-256 匹配时更新 `build/fex-collect-current`。回退在 Wine 空闲时执行 `python3 -B scripts/window_fex.py install-lifetime`，日常用 `--fex-lifetime`。原始库备份保留。

统计页以排他方式创建于实验前缀 `C:\stratos-xr\window-fex-collect-<Wine-PID>-<NT时间>.bin`。固定 4096 字节，前 64 字节为小端 `<8sII6Q`。文件名依运行区分，页内无路径、地址、映射内容或账号。字段依次为 `FXEXIT01`、版本 1、模式（1 为 control，2 为 exit）、符合条件的自退出次数、非空收集次数、被归还的块数、尝试 decommit 的字节、实际成功字节、失败字节。control 记录退出次数，不回收。现场读取可能处在多个计数更新之间，应配对同一文件并优先用退出后的稳定值。两轮都没有新文件或成功初始化的页为空时，应先检查统计覆盖。成功字节是累计的虚拟区间量，可能重复包含后来重新使用的页。评估实际收益还要对照同一场景点的游戏 PSS、SwapPss、阶段耗时和低内存结果。

宿主测试覆盖两种模式和两个目标名，其他名称与环境值均保持关闭。使用公开 rpmalloc 在合成分配中，在显式收集后归还 201,314,304 字节，保留存活块和正常重用。故障注入单独计入 67,104,768 失败字节，随后可正常重试。hw34 的匿名可写分组增加 886,892 KiB SwapPss，现有 VMA 数据无法确定该增量来自 FEX。应先用独立 PE 探针验证 ARM64EC 回调和统计页，再用实际 A/B 确认覆盖与收益。

```bash
tests/test-fex-rpmalloc-collect.sh
```

### 实机线程退出探针

在本地构建独立 x86-64 程序。只在调试容器完全空闲时执行对应的单组命令。各组间在确认程序退出后关闭空闲 Wine 会话。lifetime 要求原版回收基线，control 和 exit 要求同一份已校验的 collect 实验库。探针不启动 Steam 或游戏。

```sh
bash scripts/build-fex-collect-probe.sh
python3 -B scripts/fex_collect_probe.py lifetime
# 关闭空闲会话后安装候选，再分别运行
python3 -B scripts/window_fex.py install-collect
python3 -B scripts/fex_collect_probe.py control
python3 -B scripts/fex_collect_probe.py exit
```

每次 12 批，每批同时释放 4 个工作线程的启动门。每线程计算 16384 步无符号整数运算并正常返回，批末核实所有线程退出码。读取时只接受本轮新建的一个 240 字节结果，按同一个 Wine PID 匹配 4 KiB 计数页。主机另用 Python 计算并逐个核对 48 个结果。计数页已有至少 48 次合格退出且未出现归还失败才能通过。工作线程数与计数页的合格退出数可以不同，运行时本身也可能创建和回收线程。这里不强求一定有跨线程归还，探针耗时也不作为实际启动速度。

## FEXCore 原生链接优化探针

该构建从固定 lifetime 版读入 ARM64EC 原生链接清单，只在新建 `build/core-lto-*` 中生成 57 个 ThinLTO bitcode 对象。`LongJump.cpp` 和其他组件继续使用 lifetime 的原生对象。Ninja 只执行指定对象及其生成依赖，随后用宿主 `llvm-link` 合并 bitcode、用原 ARM64EC Clang 生成原生对象，再把它链接到原清单。构建保留 lifetime 的链接选项和 Wine builtin 签名，关闭 PE 时间戳以便复现。校验原有 DLL 的导入模块和符号、导出名称和序号、ARM64EC 机型和 4096 字节文件及节对齐。不会运行失败的 ThinLTO 最终链接任务。

```sh
bash scripts/build-window-fex.sh core-lto
python3 -B -m unittest discover -s tests -p 'test_build_window_core_lto.py'
python3 -B -m unittest discover -s tests -p 'test_window_fex.py'
```

只有固定 SHA-256 `165b3c80b019314b4a224566a376a0d75ce5fd2fc6ba14d58a9b0bde3919ca2e` 匹配时，才发布 `build/core-lto-current/fexbuild/Bin/libarm64ecfex.dll`。安装时需空闲调试前缀已用固定 lifetime 版，且最初保存的原库摘要匹配。`install-core-lto` 选装候选，`install-lifetime` 可切回，候选本地产物丢失时仍可回退。在 install 与 launch 分别显式指定 `--core-lto` 才允许测试这个 SHA。默认启动器继续使用 view，lifetime 仍需显式指定。导入导出验证与主机回退测试不能代替设备上的线程、异常和调试行为验收。

#### 独立验证及游戏启动对照

先在原 lifetime 与候选之间做两轮正反顺序各 7 个进程的算术测试。每个进程执行 344064 次调用，使用同一组 1024 个自有函数，探针关闭持久化缓存。四批的 28 个进程均通过结果校验。首次遍历的进程中位值从 35369.672 ns/次降至 33724.799 ns/次，热执行从 369.250 降至 365.485 ns/次。只表示这组探针中的首次遍历下降 4.65%，热执行下降 1.02%。候选另通过 12 轮共 48 个工作线程结果校验。线程测试的 32.37 毫秒为单次观测。

```bash
d=build/fex-jit-probe
python3 -B tools/probes/fex-jit/report.py --cache-state persistent-disabled \
  --group lifetime "$d"/device-lifetime-{1,2}/p*.csv --group core-lto "$d"/device-core-lto-{1,2}/p*.csv
python3 -B scripts/window_fex.py install-core-lto
python3 -B scripts/fex_collect_probe.py core-lto
```

探针退出后，核实调试容器空闲。游戏沿用原有缓存策略、硬件解码、限额和普通三图交换链。计时只看实际游戏启动，探针不参与。测试后在游戏退出、Steam 云同步成功、客户端和 Wine 全部退出的情况下切回。

```bash
python3 -B scripts/window_1080.py install --core-lto --pace --wsi
python3 -B scripts/window_1080.py launch --steam-tray --core-lto --pace --wsi --gpu-color --conversion-meta
# 核实空闲后
python3 -B scripts/window_fex.py install-lifetime
```
