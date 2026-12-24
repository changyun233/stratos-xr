# PICO 完整启动的 FEX 代码归因

2026-12-24，B3110，Steam Win32 27379955。沿用完整内容、72 FPS、严格 TSO、选择性失效和 4096/5120 MiB DXGI 限额。四视图 D3D12 样例提交 2100 帧，释放 2098 次，正常退出。游戏确认 c2.qti.avc.decoder、Adreno 转色和严格注册表检查，约第 301 秒已记录 13,413 帧硬解。未进入飞行。

从游戏进程创建起，首次确认 Start 为 316.65–318.91 秒。约第 325 秒按键后画面仍在 Start，约第 340 秒再次按键，348.09–350.77 秒确认地球主菜单，消息响应 18 ms。含人工等待，与此前 349.33–351.87 秒重叠。仅到 Start 已超过 100 秒目标。第四组为 112.5978 秒（main 94.9041、system 1.7495、broadcast 15.9438），此前两轮为 114.2818 和 116.4298 秒。第三、四组首次完成轮询约在第 84 和 197 秒，期间主线程运行 64.221 秒、可运行等待 23.028 秒。单轮诊断无法证明提速。

## 周期采样

14 个约 5 秒的窗口按进程实际年龄和挂载记录分类。表中 a 后数字是计划采集秒数。分母为对应角色全部 cpu-cycles 叶样本。普通工作线程不含 LongWorker。独立的 instructions 流单独报告，样本占比不能换算成墙钟、IPC 或可节省秒数。

| 窗口 | 主线程落入存活 FEX 缓冲区 | 普通工作线程 | 渲染线程 |
|---|---:|---:|---:|
| a8、25（实际约 12–17、28–33 秒） | 495/495 | — | — |
| a95、120、145、170（第四组） | 353/432 | 1484/1633 | 78/632 |
| a220、250、280（第四组后） | 366/514 | 47/115 | 73/587 |

按代际、区间指纹及相对 PC 的 64 字节分桶，每个窗口各取前八。早期主线程命中 198/495，第二窗有 96/238 命中上一窗前八。第四组普通工作线程命中 966/1633，后三窗有 748/1307 命中各自上一窗前八。过渡窗 a195 的普通工作线程只有 29/249 落入存活缓冲区，零命中上一窗前八。第四组后三窗主线程各自前八合计 96/514。不能将第四组结论推广到整个启动。

下一步在翻译时记录热点块的 IR 操作类别与代码范围，再与调度唤醒及主线程依赖配对。先验证高频区间是否执行有效工作。即使 FEX 将 PAUSE 翻译为 Yield，也无法由分桶推断热点就是自旋。同步后端和页保护的实测见[等待探测](WINE_SYNC_RESEARCH.md)和[页保护对照](WINE_BIONIC_RUNTIME.md)。

## 复测与边界

遵循[前缀与计数归档规则](FEX_PRIVATE_EXEC.md)。从 oryon-10x 开始，确认 Wine 空闲且旧计数已归档。两次干净构建的 DLL 均匹配 window_fex.py 中固定的 SHA-256。只在隔离的 xuser-4 使用诊断版。

```bash
bash scripts/build-window-fex.sh oryon-jit
python3 -B scripts/window_fex.py install-lifetime
python3 -B scripts/window_fex.py install-oryon-jit
python3 -B scripts/xr_direct.py
# 确认四视图、释放及正常退出，等待 Wine 空闲
python3 -uB scripts/xr_direct.py --game-webview --10x --fex-mode oryon-jit
```

按[启动采样](DIRECT_BOOT_PROFILE.md)在另一终端生成本轮 boot.json 和 watch。wine_pid 使用 Wine 游戏 PID，boot.json 使用 Android 游戏 PID。实测由 fex_profile_device.py 分别捕获前后快照。以下集成命令可为每个新窗口自动生成同名 -pre.bin、-post.bin 和对应元数据。分析时传入同一轮按时间排列且互不重叠的窗口。

```bash
python3 -B scripts/record_boot_profile.py --sched --memory --jit-wine-pid "$wine_pid" "$run/boot.json" "$run/a95.pftrace"
python3 -B scripts/record_boot_profile.py --sched --memory --jit-wine-pid "$wine_pid" "$run/boot.json" "$run/a120.pftrace"
python3 -B scripts/boot_jit.py --trace-processor "$TP" "$run/boot.json" "$run/watch" "$run/a95.pftrace" "$run/a120.pftrace"
```

私有 64 KiB 计数文件的偏移 1024 起放置 STFXJIT1、64 位计数和 382 个只追加的代际槽。对起址及可用长度两个小端 uint64 做 FNV-1a，最低位置一，最高位在释放前置一。日志不保存原始地址或代码。分析检查快照摘要、进程身份、BOOTTIME 边界与采样质量，拒绝溢出、未发布或倒退的代际。仅将前后同槽仍存活且区间指纹匹配的匿名映射叶样本计入 FEX。未登记、被拆分或窗口中途新建和释放的映射可能漏计。指纹可能碰撞，同一缓冲区内的代码替换也无法由此识别。

本轮正常关闭后确认 Steam 同步结束、Wine 空闲，归档计数并恢复 UserCfg。依次使用 window_fex.py 的 install-lifetime、install-oryon-10x 恢复并校验原 DLL。原始采样、计数与截图留在本地。

## 追踪到发射操作（2026-12-24 第二轮）

同一设备及完整内容，严格 TSO、72 FPS、硬解与 GPU 转色。D3D12 样例 2100 帧、四视图、2098 次释放并正常销毁。游戏约第 280 秒确认 c2.qti.avc.decoder 已输出 11,488 帧。确认 Start 为 337.47–340.23 秒，按一次 Start 后确认地球、菜单控件与 14 ms 消息响应，创建至可交互 **349.43–356.77 秒**（含人工等待）。第四组 118.9987 秒，其中 main 100.9427 秒、system 1.8029 秒、broadcast 16.2526 秒。第 331 秒轮询到系统 MemAvailable 504 MiB。此次同时增加编译标记、采样、临时线程亲和性测试，不能隔离某一项对整轮的影响。已正常退出、确认同步、归档、恢复配置和 oryon-10x。未切换默认路径。

### 操作级结果

17 个窗口通过时钟、进程、缓冲区代际和调度质量检查。以下取预先按阶段分组的窗口，计量单位是 cpu-cycles 叶样本。普通和 TSO 读写仅统计 LOADMEM、STOREMEM、LOADMEMTSO、STOREMEMTSO 四个 IR 编号。未分类包含入口、辅助片段以及发射循环外的跳转，保留在分母内。

| 角色及窗口 | 总样本 | FEX | 四类读写 | EXITFUNCTION | FEX 内未分类 |
|---|---:|---:|---:|---:|---:|
| 主线程 a8、25 | 517 | 517 | 140 | 77 | 107 |
| 第四组主线程 a105、118、131、144、157、170、183 | 813 | 634 | 186 | 70 | 202 |
| 同期普通工作线程 | 2347 | 2146 | 1159 | 36 | 281 |
| 挂载后主线程 a230、260、290 | 460 | 265 | 36 | 23 | 107 |

普通工作线程各窗口最热八个 64 字节区间累计 1404 个样本，其中读写 870 个（普通读取 510、TSO 读取 167、普通写入 130、TSO 写入 63）。没有直接命中 YIELD、WFET、CAS、ATOMIC 或 FENCE 的周期样本。PMU 可能偏移，普通 load 和分支也能轮询，无法排除等待。早期主线程最热八区间内 EXITFUNCTION 占 57/204，需区分直接链接、间接跳转与返回 dispatcher。此操作名不代表每次都经过慢路径。

### 调度候选

用 [WinHandler 探针](../tools/probes/fex-worker-affinity.c) 在 Wine 内枚举游戏的 7 个 ACE 普通工作线程。只对这些线程调用 SetThreadAffinityMask。两次启动探针，各执行两轮限制 14 秒，中间恢复 13 秒。保存的原始掩码均为 255，恢复调用均返回 15，内核实际允许 0–5，限制时为 0–3。未动渲染、主线程或系统 cpuset。提交版增加了句柄归属和失败检查，已交叉编译，实测用的是检查较少的同算法探针。

下表按采样窗口汇总已闭合的调度区间，单位 ms。窗口间工作量不同，a157 末尾靠近切换，不将其当作严格对照。限制窗口工作线程在 CPU 4–5 上的运行时间均为 0。

| 窗口 | 允许核 | 主线程运行 | 就绪等待 | 睡眠 S | 普通工作线程合计运行 |
|---|---|---:|---:|---:|---:|
| a105 | 0–3 | 3988 | 576 | 396 | 2138 |
| a118 | 0–5 | 2793 | 1082 | 1106 | 5568 |
| a131 | 0–3 | 2351 | 1225 | 1403 | 12047 |
| a144 | 0–5 | 2669 | 1352 | 950 | 8931 |
| a157 | 切换附近 | 1924 | 1326 | 1728 | 8039 |
| a170 | 0–3 | 1954 | 732 | 2291 | 4310 |
| a183 | 0–5 | 1901 | 1494 | 1580 | 9018 |

a170 相比 a183 少排队 762 ms，但多睡眠 711 ms，仅多运行 53 ms。此对照没有证明缩小工作线程核集能加速关键路径。未在正常配置部署。

### 两条读取改写的上限测试

[Android AArch64 合成测试](../tools/android/fex_load_pairs.c) 用相邻的两个普通 64 位读取得到索引和值，再查 64 KiB 表。比较独立 LDR、成对 LDP、把 ADD 移位地址计算折入 LDR 以及二者组合。使用 NDK 27 的 aarch64-linux-android28-clang -O2，临时 shell 进程依次用 taskset 20、80、80、20，轮换测试顺序。每轮每项处理 2²¹ 对输入，预热四轮后每项各核共 32 个结果，每次校验参考和。下表是线程 CPU 时间中位数，单位 ns/对。

| CPU 和输入 | 原版 | LDP | 变址 LDR | 组合 | 组合降幅 |
|---|---:|---:|---:|---:|---:|
| 5，32 KiB | 1.3928 | 1.2887 | 1.3834 | 1.1975 | 14.0% |
| 5，8 MiB | 1.4229 | 1.3325 | 1.4041 | 1.2571 | 11.7% |
| 7，32 KiB | 0.9110 | 0.9582 | 0.7770 | 0.7624 | 16.3% |
| 7，8 MiB | 1.1106 | 1.1301 | 1.0528 | 0.9912 | 10.8% |

CPU 7 单独用 LDP 反而慢。FEX 的 GenerateMemOperand 已支持部分变址。第四组普通工作线程 589 个 LOADMEM 样本中有 276 个相邻位置也标为 LOADMEM，主线程只有 8/52。两者均未命中紧跟 ADDSHIFT 的普通 LOADMEM。相邻标签可能来自同一个操作，不能证明地址连续、寄存器独立或执行顺序。未将合成组合强行应用到游戏。

下一步优先在发射时统计相同基址、连续偏移、无寄存器依赖、满足对齐和同一访存异常边界的普通读取。排除 TSO、原子、跨客体指令异常点、监视点和有副作用的访问。只在确认覆盖率后做单变量候选。并行检查早期主线程的出口链接和挂载后未分类区间。即使全部消除第四组，仍需解决其余约 230 秒。整轮验收仍以关闭诊断的同内容对照为准。

### 复测

沿用上节启动步骤，将 oryon-jit 换成 oryon-ir。诊断版本在原日志外独占创建 128 MiB 的 window-ir-v1.bin，按缓冲区代际分配区间，每条 A64 指令一个字节，记录发射时 IR 类别，无操作数或程序字节。零为未分类，编号 ≥255 合并，空间不足的区间显示 untracked。重置的缓冲区退出跟踪。该文件和采样均只在本地保留。IR 编号解析依赖对应固定 DLL 构建目录中的 IRDefines.inc。

```bash
# 每个窗口选择新文件名
python3 -B scripts/record_boot_profile.py --sched --memory --jit-mode oryon-ir --jit-wine-pid "$wine_pid" "$run/boot.json" "$run/a105.pftrace"
# 正常退出并确认同步和 Wine 空闲后，先归档再切回原版
python3 -B scripts/fex_profile_device.py --mode oryon-ir --wine-pid "$wine_pid" archive --ir-output "$run/ir"
python3 -B scripts/boot_jit.py --trace-processor "$TP" --ir "$run/ir" "$run/boot.json" "$run/watch" "$run/a105.pftrace"
```
