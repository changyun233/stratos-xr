# Direct 硬解启动与 FEX 对照

[100 秒启动方案、收益边界和实验顺序](BOOT_100S_DESIGN.md)

2026-12-24，在无线 ADB 连接的 PICO B3110 上使用 Steam 27379955、Turnip V37、同一份 oryon-10x DLL 和 4096/5120 MiB 限制。两轮都通过游戏进程的高通 AVC 和 Adreno 转色检查。基线第一次尝试中轻量客户端在游戏进程创建前退出，未计时。重试后完成第四组挂载即请求正常退出。第二轮只增加 `--fex-mode oryon-10x`，启用按页失效和它所需的私有计数器，另采集计数与进程内存。

| 观察项 | 默认硬解 | 硬解加按页失效 |
|---|---:|---:|
| 首次轮询到第三组完成，进程年龄 | 100 s | 73 s |
| 首次轮询到第四组完成，进程年龄 | 239 s | 192 s |
| 第四组主执行 | 122.4780 s | 95.8633 s |
| 第四组系统更新 | 1.7808 s | 1.7593 s |
| 第四组通知广播 | 15.8477 s | 16.6587 s |
| 第四组总计 | 140.1068 s | 114.2818 s |

第四组减少 25.825 秒（18.4%），差异主要在主执行。第二轮在约 168 秒时累计 146 次局部失效，直到第 190 秒计数仍为 146。默认配置没有启用计数器，无法直接比较重复翻译次数。早期两轮主线程运行时的平均频率分别为 1901 和 2745 MHz，第 146–152 秒附近的样本均约 2746 MHz。每轮只有一次有效测量，先后顺序、缓存冷热、调度与内存压力均可能影响结果。保留按页失效为可选项，不改变干净的 `--10x` 配置。

## 复现

在[硬解和四视图样例](DIRECT_PICO.md)验证成功、Wine 空闲、已安装校验过的 oryon-10x 且计数文件已归档的独立前缀中运行。保留轻量 Steam 和既有 WebView 会话。基线省略最后一条的 `--fex-mode oryon-10x`。

```sh
python3 -B scripts/vr_profile.py apply --quad-10x
python3 -B scripts/xr_direct.py --game-webview --10x --fex-mode oryon-10x
```

按[启动计量](BOOT_STAGES.md)从同一进程记录创建时刻，另开终端执行 `bash scripts/live-probe.sh watch`。用 [FEX 计数流程](FEX_PRIVATE_EXEC.md#reproducing-the-device-comparison) 的 Wine PID 读取计数，Android PID 核验视频输出。正常退出、同步完成且 Wine 退出后，按该流程归档计数并用 `python3 -B scripts/vr_profile.py restore` 恢复配置。不要覆盖已有计数文件。

两轮本地目录分别为 `build/boot-hw-full` 和 `build/boot-hw-exec`。频率和运行时间可用以下命令对任一目录复算。Perfetto v59.1 使用的 SQL 为 [boot_profile.py 中的 QUERY](../scripts/boot_profile.py)。频率按主线程调度时间和同核频率记录的交集加权，分母为实际覆盖的纳秒数。

```sh
python3 -B scripts/boot_profile.py --trace-processor "$TP" "$run/boot.json" "$run/watch" "$run"/a*.pftrace
```

## 完整菜单确认

按页失效轮从进程创建至观察到可交互主菜单为 **349.33–351.87 秒**。头显可见地球、自由飞行和活动等控件，AceApp 消息泵响应 4 ms。按 100 秒预算仍需减少 249.33–251.87 秒。此处记录观察时刻，不能精确推断菜单首次可交互时刻。

第四组完成至确认 Start 为 121.04–133.17 秒。确认 Start 至第一次输入为 3.94–8.46 秒。第一次输入后画面仍停在 Start，进程年龄 344.03–346.27 秒再次发送输入。第一次输入至菜单确认合计 25.83–30.76 秒。未扣除人工等待。第四组完成至菜单确认共 155.33–167.87 秒。第 353 秒游戏 PSS 约 2081 MiB、SwapPss 约 4512 MiB，系统第 352 秒 MemAvailable 2341 MiB。退出后已归档 FEX 计数器并恢复 UserCfg。

```sh
run=build/boot-hw-exec
python3 -B scripts/boot_stages.py "$run/complete.json" --watch "$run/watch" --marks "$run/marks.json"
```

## 完整内容的两项实机实验

沿用上面的按页失效配置，保留全部内容、联网服务、默认硬解和 GPU 转色。每次只加一个选项，未清缓存。以下是单轮筛选，频率和缓存状态没有配平。此前笔记本约一分钟来自印象观察；后续同构建（`27379955`）本地 Linux 主机暖缓存完整实测为 **99.65–100.44 秒**（VFS 第四组总计 36.86 秒，见[Linux 主机基线](BOOT_STAGES.md#linux-主机同构建基线2026-12-24)）。

- `--tso-mode no-vec-tso` 保留标量 TSO，关闭向量和 memcpy/memset TSO，半屏障仍关闭。进程环境已核验。第 82、139 秒的 IR 成功数都为 4,191。约第 100、150 秒的 5 秒短窗内主线程分别运行 4.59、4.58 秒，采样叶节点集中在 ntdll.so。没有新交换链或可关闭窗口，SIGTERM 未生效，核对进程身份后单独强制结束本轮游戏。轻量客户端完成同步。本轮按启动失败记录，尚不能确定因果，默认保留严格 TSO。
- `--dxgi-fps-limit 12` 使用严格 TSO。游戏环境和当轮 vkd3d 日志均确认 12 FPS，验证通过高通 AVC 和 Adreno 转色。该选项还可取 15、24、30，作用到游戏进程退出。仅供诊断，进入菜单后也不会自动解除。正常启动省略此参数，重新运行 Direct 启动器会从备份重建快捷方式。不要把限帧轮用于 VR 帧率验收。

在核实进程、阶段和调度数据有效后，用 [boot-roles.sql](../tools/xr/boot-roles.sql) 对比各角色已闭合的运行和排队区间。

```bash
run=build/boot-fps12
pid=$(python3 -c 'import json,sys; print(int(json.load(open(sys.argv[1]))["pid"]))' "$run/boot.json")
sed "s/__PID__/$pid/g" tools/xr/boot-roles.sql >"$run/roles.sql"
"$TP" query "$run/a145.pftrace" -f "$run/roles.sql"
```

约第 146–151 秒两轮都在第四组挂载。72 → 12 FPS 时，渲染线程运行 3.955 → 0.978 秒，主线程运行 1.903 → 2.084 秒，主线程可运行但等待调度 0.601 → 1.428 秒。七个 WorkerThread 合计运行 2.54 → 11.51 秒。短窗所处的具体工作不同，线程时间可以重叠。主线程运行时加权频率约 2.746 → 2.496 GHz，更早的第 24–29 秒约 2.745 → 1.901 GHz。不能把释放的渲染 CPU 秒数直接算成启动收益。

| 完整内容，同一按页失效配置 | 72 FPS | 12 FPS |
|---|---:|---:|
| 首次观测到 VFS3 → VFS4 的进程年龄 | 73 → 192 s | 100 → 234 s |
| 两次轮询间主线程运行 | 67.717 s | 67.604 s |
| 两次轮询间主线程可运行等待调度 | 23.301 s | 20.613 s |
| 第四组主执行 | 95.8633 s | 103.0170 s |
| 第四组系统更新 | 1.7593 s | 1.9609 s |
| 第四组通知广播 | 16.6587 s | 28.1987 s |
| 第四组总计 | 114.2818 s | 133.1767 s |

用 `boot_stages.py --watch` 输出的 `main_between_vfs3_vfs4_polls` 复核。计数来自 Android 主线程 schedstat，约 5 秒轮询一次，和游戏内部计时的边界不同。区间长度减去主线程运行和排队，余量约 28.0 → 45.8 秒。余量包括休眠、等待其他线程、I/O 和观测误差，不能直接归因。下一轮优先在正常帧率下采集连续调度和唤醒关系，找出通知广播和世界加载时主线程等的是哪条工作队列。按系统允许的频率和实际执行核心分组，匹配频率后再决定是否调整调度。保留原始默认帧率。

在上述命令中将 `boot-roles.sql` 改为 [boot-wakers.sql](../tools/xr/boot-wakers.sql)，可按主线程连续的 S → R 区间统计唤醒方。约第 146–151 秒，基线由普通工作线程唤醒的休眠累计 1,762.8 ms，渲染线程对应 2.1 ms。限帧轮渲染线程对应 712.4 ms，约第 302–307 秒达到 1,777.5 ms。提示限帧可能阻塞主线程推进。唤醒方只表示休眠结束时的关联，无法证明整个休眠都由该线程导致。

12 FPS 轮约第 375–376 秒确认 Start，第 380–383 秒首次输入，仍在 Start，第 398–400 秒重试。地球和完整菜单可见，消息泵 7 ms 响应。含人工操作的菜单确认区间为 **404.15–406.87 秒**，基线为 349.33–351.87 秒。未进入 VR 或飞行。两轮均需第二次操作，且在输入前限帧轮已经落后。12 FPS 不进入默认路径。

## 超大核和同步后端实测

2026-12-24，保持完整内容、硬件 AVC、GPU 转色、严格 TSO、72 FPS、`--10x --fex-mode oryon-10x`。本批测试只验证启动期和挂载，未计入菜单成绩。详见 [FEX 执行](FEX_STARTUP_RESEARCH.md) 和 [Wine 同步](WINE_SYNC_RESEARCH.md)。

对照轮宿主 xrBeginSession 在游戏创建前约 12 秒发生。首次观测到 VFS3 和 VFS4 分别为第 94、213 秒。主线程在两次轮询之间运行 66.791 秒，排队 23.231 秒。第四组游戏内部计时 116.4298 秒，含主执行 97.3093 秒、系统更新 1.7372 秒、广播 17.3832 秒。完成后正常退出。八个约 5 秒的 Perfetto 窗口从约第 12、39、75、101、122、146、173、199 秒开始。游戏所有线程合计运行 135.28 秒，其中主线程 23.29 秒。CPU 6–7 合计 0 个运行片段。后五个窗口位于第四组。短窗以外没有连续调度记录。

### 复现启动期注册

以 `bash scripts/build-pico.sh --quad-xr --boot-prime-probe --offline` 单独构建诊断 APK，普通构建不包含轮询逻辑，按 [Direct](DIRECT_PICO.md) 先验证 hello_xr。此次新构建四视图通过，2,100 帧，2,098 次释放，正常销毁。等待 Wine 退出后在上述游戏命令末尾加 `--boot-prime`。启动器核对 xuser-4、游戏身份、PID 和创建时钟，将一次性请求交给宿主。宿主仅把进程首线程声明为 APPLICATION_MAIN，不强制收窄可由后续工作线程继承的亲和性。常规启动不发送请求。原有四视图绑定和回退逻辑独立保留。

```sh
adb logcat -d -s StratosPrimePin:I | grep 'boot probe'
adb shell 'cat /dev/cpuset/top-app/effective_cpus /dev/cpuset/vrforeground/effective_cpus'
# run 和 TP 沿用上面的测量流程，PID 用此轮 Android 游戏 PID
for query in cores anonymous wakers; do
    sed "s/__PID__/$pid/g" tools/xr/boot-$query.sql >"$run/$query.sql"
    "$TP" query "$run/a145.pftrace" -f "$run/$query.sql"
done
```

两次启动期调用均返回 XR_SUCCESS，立即读取的前后 CPU 掩码均为 63（0x3f），后续仍属 /top-app，允许 0–5。/vrforeground 允许 6–7。宿主还请求了 CPU 和 GPU 的 75 级性能模式。[Khronos 的接口定义](https://registry.khronos.org/OpenXR/specs/1.1/man/html/xrSetAndroidApplicationThreadKHR.html)只声明线程类别。验收应以 [实际 CPU 驻留](../tools/xr/boot-cores.sql) 为准。不能由线程注册成功推断系统已改变 cpuset，回退到 5、4 也不能视为获得超大核或独占核心。

### 交换链前停滞与启动速度分别处理

诊断 APK 首次开探针时游戏在交换链前退出。第二次开探针和随后不开探针的同 APK 对照均停在交换链之前。两次停滞均保留严格 TSO，翻译尝试数停在 4,189，只有两个线程，无可见游戏窗口或对话框。超时后核对 PID 和创建时间，SIGTERM 无效后仅结束测试游戏，确认轻量客户端完成同步，归档计数并恢复配置。随后恢复了校验过的原始 APK。上一次不同 TSO 配置在旧 APK 也有同型样本，无法单独归因于 TSO、线程注册或 APK。

[boot-vprot.sql](../tools/xr/boot-vprot.sql) **仅适用于** [该版 ntdll.so](WINE_BIONIC_RUNTIME.md) 的 SHA-256。对照 ELF 内的调用指令、mprotect 导入和 Wine 的 virtual.c，推定热区为 set_vprot 调用的 mprotect_range。库已剥离内部符号，函数名为推断。下表只比较主线程的独立 CPU 周期事件，分子要求叶样本落在热区且上层对应同一调用点。

| 轮次 | 窗口编号 | 命中 / 样本 |
|---|---|---:|
| 旧 APK 放宽向量与复制 TSO，停滞 | 96、145 | 481 / 511 |
| 旧 APK 严格 TSO，正常挂载 | 70、95、120、145 | 0 / 405 |
| 诊断 APK 严格 TSO，开探针，停滞 | 70、95、120、145 | 782 / 848 |
| 诊断 APK 严格 TSO，关探针，停滞 | 70、95、120 | 565 / 634 |

设备页大小 4096。运行 `bash tests/test-wine-vprot-uniform.sh` 通过 49,159 项原版与候选差分，64 页合成用例保持一次实际 mprotect，逐页读取从 64 次降到 0。现有[候选补丁](../patches/wine/virtual-set-vprot-uniform.patch)只覆盖对齐、统一权限且不涉及写入追踪的分支。尚不清楚停滞时是单次大范围扫描还是大量重复调用，且未证明候选命中。下一步在同源诊断构建内计数调用次数、范围大小分布、权限变化和返回状态。不得将异常轮的热点占比套用到正常启动。

恢复原 APK 后核验 SHA-256 与测试前一致。四视图样例再次通过，2,100 帧、2,098 次释放、正常销毁。游戏创建交换链，第 89 秒首次轮询到第三组挂载完成。第 105 秒附近检查确认高通 AVC 输出 2,465 帧、Adreno 转色及严格注册表核验通过。第四组加载期间请求正常退出，确认同步完成、Wine 空闲，归档计数并恢复 UserCfg。没有重测完整菜单。诊断 APK 与原包还存在 libSDL2.so 文件校验差异，未做配平，不能归因于某一个改动。诊断开关不进入默认构建。

下一步按正常轮与异常轮分开评估。正常轮先核实 FEX 代码缓存代际，再查普通工作线程在哪些翻译块或等待上消耗时间。异常轮先量化 Wine 页面保护调用，再决定是否构建同源补丁。后续调试实验见下节。未改写系统 cpuset、频率或温控。

## 2026-12-24 调度复查

[完整启动的 14 个采样窗口](BOOT_JIT_PROFILE.md)中，主线程只观察到 CPU 0–5。系统 task_profiles.json 的 ProcessCapacityMax 对应 TOP_APP（0–5），PicoVrForegroundCapacity 对应 VR 前台组（6–7），WINVMPerformance 和 PicoWINVMCapacity 指向 WINVM（0–7）。WINVM 空闲时没有任务，tasks 由 system 管理。应用已声明游戏和 VR，系统游戏模式仅列出 standard 和 custom。仍需验证受支持的进程分组入口和实际线程驻留。独立 shell 程序有权在 0–7 上运行，不能据此推断 Wine 继承了相同权限。未修改系统调度组、温控和频率。

## 翻译块和文件描述符读取

[MaxInst 与 evshim 实验](BOOT_FEX_EVSHIM.md)记录了游戏专用的块长配置、Android 读取候选、未命中事件采集与 Bionic 符号验证。两个启动参数都仅供显式对照。早期翻译数停滞时主线程仍在满核运行，挂载结束后的文件读取则有可测量的路径查询成本。

## B3110 通过 ADB 验证 CPU 6–7

2026-12-24，Steam 27379955、完整内容、oryon-10x、严格 TSO、FEX 块长 500、原版 evshim、4096/5120 MiB 限额。普通 APK 启动时 Wine 在 /top-app，只允许 0–5。调试版 APK 的 run-as 进程在根 cpuset，允许 0–7。保留 APK 的 X 服务、会话与 XR 生命周期，通过同一应用 UID 启动整棵 Wine 进程树，避免把两种启动环境下的 Wine 客户端和服务端混用。无需更改系统 cpuset 或提权。

这是开发机调度实验。设备上的普通进程与 run-as 进程具有不同的 Android 调试上下文，观测到的 Seccomp 分别为 2 和 0。启动方式还会改变工作线程可用核心、调度竞争和换页行为。保留普通 APK 默认路径。仅在受信任的调试设备使用，保持无线 ADB 连接直到退出。若弹出账号关联请求，交由账号所有者处理。

按 [Direct 流程](DIRECT_PICO.md) 准备 xuser-4 和已关联的轻量客户端。以下命令逐项运行，等上一轮退出、确认同步和 Wine 空闲后再进行下一轮。按原流程应用和恢复相同的画质设置。

```bash
python3 -B scripts/xr_direct.py --adb-cores all
python3 -B scripts/xr_direct.py --game-webview --10x --fex-mode oryon-10x --adb-cores all
python3 -B scripts/xr_direct.py --game-webview --10x --fex-mode oryon-10x --adb-cores prime
```

- all 让系统在 0–7 上调度。prime 在首次交换链创建后只对已校验的游戏主 TID 请求 6–7。之后新建的线程可能继承该掩码。游戏也可能重设掩码。用 [boot-cores.sql](../tools/xr/boot-cores.sql) 核实驻留。
- 临时快捷方式在宿主读取后恢复。退出时等待启动进程结束，检查游戏及轻量客户端已退出、同步已完成，再清理带本轮唯一标记的残留 WinHandler。异常断线时先检查实际进程和同步记录。
- 原型在启动早期短暂请求 6–7，随后恢复 0–7。第 12.6 秒起的窗口主线程 4937/4937 ms 在超大核，第 28.9 秒起只有 705/4709 ms。交换链初始化前后的早期请求曾被重置，约 65 秒再次绑定。第 70–310 秒的十个 5 秒采样窗口，主线程累计 31.69 秒运行时间全部在 6–7。该轮包含手动调整，正式开关只在交换链后请求一次。
- 约第 56 秒开始每两秒读取 scaling_max_freq，6–7 上限持续为 1497600 kHz，菜单确认前 0–5 为 1900800–2745600 kHz。第 100–175 秒的四个采样窗口，主线程运行时加权频率约 1.36–1.47 GHz。芯片标称峰值不能用于估计加速比。
- 第四组挂载 115.0553 秒，其中主执行 98.2333、系统更新 2.5318、广播 14.2900。约第 300 秒主线程累计可运行等待 14.17 秒，前一轮 [evshim 实验](BOOT_FEX_EVSHIM.md) 同期约 33.66 秒，第四组仍需 115.2518 秒。
- 高通 AVC 严格审计通过，观测到 12,259 帧。约 317–319 秒确认 Start，330.85–333.67 秒确认完整交互菜单，含人工等待。消息泵 123 ms。未达到 100 秒。先按 all 和 prime 交叉复测，分开评估开放全部核心和固定主线程的效果。
- 调试样例实测四视图 2100 帧、释放计数 2098、宿主绘制与 xrDestroyInstance 成功，外层 Wine 启动器仍返回 1。仅当样例已通过验证且 Wine 已空闲时单独打印该警告。游戏路径仍报告非零退出。原型游戏退出后确认 shutdown-complete=1，手动结束残留 WinHandler 后归档并恢复 UserCfg。新增的按会话标记清理已在样例复验，完整游戏尚未用封装后的命令复测。

## RVA 局部 TSO 放宽（`oryon-vol`）、4K 媒体缓冲池与线程分区实验

2026-12-24，沿用独立 `xuser-4`、完整内容、4096/5120 MiB DXGI 限额、`libmap_merge_shim.so`、`libstratos_turnip_ahb.so` 与持续高通 `c2.qti.avc.decoder` 硬解 + Adreno GPU 转色，针对启动期翻译内存序、4K 循环视频缓冲与核心竞争新增三项可选开关（默认 `--10x` 与 `oryon-10x` 路径保持不变）：

1. **按 RVA/模块放宽标量 TSO（`oryon-vol` + `--fex-volatile-meta`）**：
   - 全局关闭 `FlightSimulator2024.exe` 标量 TSO（`--fex-game-tso off`）会在主代码段 `.text[0]`（`RVA 0x00001000..0x07de5a00`）的无锁纤程/工作窃取调度器处触发 `0xC0000005` 访问违例（`+0x04466E6C`）；热 FOZ `DiskCache=1` 亦会与自修改解压段冲突导致交换链创建前退出，故 `--fex-fast-boot` 默认保持 `strict` TSO 与 `DiskCache=0`。
   - [extended-volatile-metadata-fix.patch](../patches/fex/extended-volatile-metadata-fix.patch) 修复了上游 FEX 2610 `ExtendedVolatileMetadata` 的三处缺陷：无指令例外列表时 `BlockInForceTSOValidRange` 未置位导致整段失效、`FLAG_FORCE_TSO`（`XCHG`/隐式 `LOCK`）被区间覆盖以及并发加载 DLL 时 `ForceTSOValidRanges` 缺少读写锁保护（`ForceTSOMutex`），并补充小写模块名匹配。
   - 构建并校验 `oryon-vol`（先通过四视图 `hello_xr` 2,100 帧与 2,098 次释放）后，可通过 `--fex-mode oryon-vol --fex-fast-boot --fex-volatile-meta` 仅对单线程自解压段 `.text[12]`（`d184000-e543a00`）及纯计算中间件 DLL 放宽标量 TSO，保留主引擎严格 TSO。
2. **4K 媒体帧缓冲复用（`--mf-pool`）**：
   - `stratosmfpool.dll` 复用 4K `IMFMediaBuffer`，保留每帧复制路径。有池轮保持高通硬件 AVC 持续解码并通过 `--verify-video`，第 1–4 组 VFS 挂载期间采得的 `SwapPss` 均为 `0 KiB`、`MemAvailable` 为 `2.0–3.2 GiB`。后续无池轮截至第四组的 `SwapPss` 样本也均为零。两轮缓存、试验顺序和温度未配平，尚无缓冲池对 ZRAM 换页或 `wine_threadpool` 复制负载的因果测量。
3. **8 核工作/后台线程分区（`--adb-cores turbo`）与恢复弹窗探针**：
   - [direct_cores.py](../scripts/direct_cores.py) 新增 `turbo` 模式，将 2D 阶段渲染、媒体、音频及辅助进程放到后台核掩码 `0xc0`，同时确保包含 `wine_threadpool` 在内的全部工作线程保留在快核 `0x3f`，并在会话结束时退出后台轮询子进程；[live-probe.sh](../scripts/live-probe.sh) 新增 `press-continue` 用于处理异常退出后的恢复确认框。

```bash
bash scripts/build-window-fex.sh oryon-vol
python3 -B scripts/window_fex.py install-lifetime
python3 -B scripts/window_fex.py install-oryon-vol
python3 -B scripts/xr_direct.py
# 等待 Wine 空闲后运行可选组合；测试结束并归档计数后切回 install-lifetime && install-oryon-10x
python3 -B scripts/xr_direct.py --game-webview --10x --fex-mode oryon-vol \
  --fex-fast-boot --fex-volatile-meta --mf-pool --arm64ec-middleware --evshim-fast-read
```

## 原生调度与 Start 计时复测

先按 [Direct 流程](DIRECT_PICO.md)核对设备和隔离前缀，完成四视图样例并等待 Wine 退出。两种命令各跑一轮，两轮之间先确认游戏正常退出、轻量客户端同步完成、Wine 空闲并归档 FEX 计数器。仅对第二轮打开 ADB 调度开关。两轮均使用已安装的 oryon-10x，保留严格 TSO、持续硬解和 GPU 转色。

```bash
python3 -B scripts/xr_direct.py --game-webview --10x --fex-mode oryon-10x --mf-pool
# 完成本轮退出和归档后再启动下一轮
python3 -B scripts/xr_direct.py --game-webview --10x --fex-mode oryon-10x --mf-pool --adb-cores turbo
```

`turbo` 使用 [Android 原生调度器](../tools/android/direct_cores.c)。可通过 `bash scripts/build-direct-cores.sh` 预编译。脚本在产物缺失或过期时自动构建，使用 NDK 27.0.12077973、arm64、API 28。调度器检查应用 UID、进程名称和本轮会话标记。游戏线程超过 12 个后每 4 秒扫描一次，仅在掩码不符时请求修改。比较 CPU 5 和 6 的频率上限决定分区，频率上限无法代表实际驻留频率。通过 `adb logcat -s StratosCores:I` 核对本轮峰值线程数、修改和失败次数。若未匹配游戏线程，不能把结果作为调度生效的证据。与普通启动对比时，ADB 路径本身也改变了调度组。隔离线程分区效果需额外用 `--adb-cores all` 对照。

在另一终端为本轮记录 `boot.json` 和 `watch`，沿用上文流程。第 4 组挂载完成、接近 Start 时可在装有 OpenCV Python 和 pico-cli 的主机上执行以下命令。设置 `ANDROID_SERIAL`，使用本地确认过的中文双蓝按钮空间截图作为参考。当前标定为 1920×1080，两个标签左上角约为 (1039,928) 和 (1347,922)。

```bash
python3 -B scripts/direct_start.py "$run/boot.json" "$run/watch" \
  build/boot-hw-exec/start.png "$run/marks.json" --attempts 12 --press
```

默认仅识别。显式传入 `--press` 后，连续两张新截图的“可访问性”和“开始”文字、间距及蓝色背景均匹配时调用一次 `press-start`，该探针发送两次鼠标点击。识别时检查 Android PID、启动时钟刻度和构建号。发生超时或输入结果不明时不会重试，已预留的输出文件可能为空。截图只存入临时目录。头显移动、悬停高亮或语言不同可能导致漏检，此时目视检查。账号链接由所有者处理。计时覆盖第二张截图和探针调用的各自时间区间，仍须确认地球、菜单控件和消息泵响应后再记录 `menu_ready`。使用 [分阶段热点分析](BOOT_STAGE_HOTSPOTS.md) 处理另行采集的 oryon-ir 诊断窗口。

### 2026-12-24 B3110 实机观察

先跑四视图 D3D12 样例，记录 2100 帧、2098 次 AHB 释放、宿主绘制与实例销毁成功。普通缓冲池首次尝试约第 42 秒退出，未创建交换链，原因未确认。归档后重试和之后的原生 turbo 轮均使用构建 27379955，保持完整内容，已验证硬解和 oryon-10x。以下取自本地 `build/device-mf-test/` 的 `pool-retry` 与 `turbo2`，每种配置仅有一轮成功样本。

| 观测 | 普通缓冲池 | 缓冲池 + ADB turbo |
|---|---:|---:|
| 首次轮询到第三组完成 | 167 s | 167 s |
| 首次轮询到第四组完成 | 337 s | 301 s |
| 第四组游戏内部计时 | 170.7264 s | 135.6819 s |
| 上述两次轮询间主线程运行 | 85.806 s | 83.839 s |
| 上述两次轮询间主线程就绪等待 | 32.943 s | 16.630 s |
| 第四组完成轮询时系统 MemAvailable | 1038 MiB | 1678 MiB |
| 观察到 Start | 约 467 s，目视 | 387.01–388.13 s，双帧识别 |

`boot_stages.py` 的 `main_between_vfs3_vfs4_polls` 统计 5 秒轮询边界内的调度计数，不能与游戏内部计时逐毫秒对应。turbo 轮通过会话标记和实际线程掩码核验，2D 渲染线程在 6–7，主线程和 Wine 线程池在 0–5。原生调度器在 Wine 重置主线程掩码后重新应用了目标值。两轮第四组相差 35.0445 秒（20.5%），仍慢于历史按页失效轮的 114.2818 秒。测试顺序、频率、缓存和 ADB 调度组未配平。两轮都开启缓冲池，无法单独估计缓冲池的净收益。第四组结束前两轮采到的 SwapPss 都为零，世界加载后段均出现大量换页。

普通轮识别探针较早结束，加载画面未触发输入。目视确认 Start 后手动调用一次 `press-start`，约第 522 秒抓到完整地球和菜单，随后窗口响应 27 ms。该时间来自主机截图时间与设备轮询的近似对照，缺少完整的 Android 时钟夹区。turbo 轮自动识别后在第 388.26–390.48 秒调用同一探针，按设备时钟在第 **420.58–425.19 秒** 确认完整菜单及 25 ms 窗口响应。两轮确认方式不同，不以端到端差值推算提速。普通轮和 turbo 轮最低 MemAvailable 分别为 582、642 MiB，峰值 SwapPss 分别为 4,940,260、4,431,276 KiB。没有进入 VR 或飞行。

turbo 退出统计为 `game_threads=129 changes=169 failures=0`。游戏正常收到关闭请求后，ADB Wine 启动器返回 1，保留为异常。另行确认本轮游戏已结束、Steam 同步完成、探针结果为 0，调度器和 wineserver 均已退出。已归档计数并还原原版 winegstreamer 和快捷方式。复算本轮观测区间：

```bash
run=build/device-mf-test/turbo2
python3 -B scripts/boot_stages.py "$run.menu-boot.json" --watch "$run.watch" --marks "$run.marks.json"
```

### 同日无缓冲池 turbo 复测

本地 `build/device-no-pool/game.*` 使用 `--game-webview --10x --fex-mode oryon-10x --adb-cores turbo`。已核实严格 TSO 三项、磁盘缓存关闭、没有 `STRATOS_MF_POOL`、持续高通硬解和实际线程分区。前述有池 turbo 实测命令未传 `--10x`，与上文推荐复测命令有差异。本轮多出的三缓冲和休眠镜像变量由 [xrCreateInstance](../bridge/stratos_xr_pe.c) 读取，测试未切换到游戏 VR。两轮缓存状态未知，顺序和温度未配平。

| 观测 | 有池 turbo | 无池 turbo |
|---|---:|---:|
| 首次观测 VFS3 / VFS4 | 167 / 301 s | 95 / 210 s |
| 第四组内部计时 | 135.6819 s | 113.3412 s |
| 两次轮询间主线程运行 / 就绪等待 | 83.839 / 16.630 s | 68.891 / 21.122 s |
| VFS4 轮询时 MemAvailable | 1678 MiB | 1068 MiB |
| Start 确认 | 387.01–388.13 s | 340.42–342.88 s |
| 完整菜单确认 | 420.58–425.19 s | 514.35–517.39 s |

无池轮至第四组结束的 SwapPss 样本也均为零，因此不能凭此前观察推断缓冲池消除了挂载阶段换页。无池轮较早出现 Start，但首次输入（343.03–345.42 秒）后仍为白色高亮按钮。再次输入（468.15–470.25 秒）后看到黑屏过渡，随后确认完整地球、菜单卡片及窗口响应 26 ms。两轮输入延迟不同，总时长保留全部等待，不用其差值评估缓冲池。无池轮未达 100 秒。

为这种已目视确认的高亮状态增加了独立的 `direct_start.py --highlighted` 选项。它只匹配上移的黑字白底“开始”和相邻蓝色“可访问性”。原探针默认仍要求双蓝按钮。需要重试时使用新的输出文件，保留第一次的 marks，避免覆盖首次确认和输入时间。此次高亮识别使用本轮截图离线验证，实机重试由操作员触发。

无池轮最低 MemAvailable 596 MiB、最高 SwapPss 5,319,544 KiB。游戏建立后销毁了 XR 实例，未建立游戏 XR Session 或交换链。调度器退出统计为 `game_threads=131 changes=174 failures=0`。ADB Wine 启动器再次返回 1，单独确认 Steam 游戏结束、同步完成和探针成功，归档后恢复快捷方式与原版 winegstreamer。

### 温控与已请求退出的证据

操作员确认设备空闲后启动游戏，同轮生成 `boot.json` 后可运行以下观测。默认每 20 秒检查 Android 热状态及 CPU5/6 当时的频率上限，用 `CLOCK_BOOTTIME` 夹定采样区间。缺测在本地记录，保留其余进度和采样。系统热状态 4 或更高时可用示例中的 `--stop-status 4` 暂停后续调度窗并提示操作员检查系统状态。热观测默认只记录，不影响其他采样。配套的 `record_direct_windows.py` 启动每个 Perfetto 窗前检查当轮的 `stop-sched`。已开始的窗口自然结束，保留原始时钟。

```bash
python3 -B scripts/direct_thermal_watch.py "$run" --stop-status 4 &
python3 -B scripts/record_direct_windows.py "$run"
```

已确认本轮 Winlator 游戏在前台而空间截图失败时，可用 `direct_start.py --display-capture` 读取官方普通显示截图。两种截图方式都要求连续两帧匹配 Start 和可访问性按钮。

由操作员判断并请求正常退出。热观测脚本只读游戏身份、时钟和热状态，且只在主机写入记录和停止标记。使用已验证的本轮 Wine 游戏 PID，可单独调用正常关闭助手。先自行确认游戏身份和前台，再显式发送一次 `WM_CLOSE`。助手核对目标进程和窗口，在等待期间保持同一个 Windows 进程句柄。先将 `LLVM_MINGW_ROOT` 指向包含 `bin/x86_64-w64-mingw32-clang` 的 llvm-mingw 根目录，再构建助手。运行目录用 `run` 指定，目标用已经核对的 `ANDROID_SERIAL` 和本轮 `wine_pid` 指定。

```bash
bash scripts/build-direct-close.sh
bash scripts/live-probe.sh normal-close "$ANDROID_SERIAL" "$wine_pid" >"$run/close-proof.txt"
```

归档须另行验证本轮 Steam `shutdown-complete=1`、游戏和 Wine 已退出。若助手等待超时，只记录关闭请求已发送及进程退出码未知。此时从同一身份读取的计数标记为关闭后仍存活快照，不能用于正常退出的终态比较。诊断版可用 `jit_origin_trial.py exit-mark` 记录发送关闭请求前的设备时钟，再由 `archive --close-proof` 读取同轮报告，只有可证实退出码为 0、同步完成且诊断页已终结才计入正常退出终态。

## 2026-12-25 启动诊断交接

同一 Steam 构建 27379955、完整内容、已关联轻量 Steam 会话、严格 TSO 与原硬解路径。下表是 Android 游戏进程创建后的首次轮询年龄。所有轮次均未确认可见 Start、未发送游戏 Start 输入、未验收完整菜单，也没有进入飞行。

| 轮次 | 配置和问题 | VFS3 / VFS4 首次观测 | 截止与收尾 |
|---|---|---:|---|
| ③ 原版基线 | oryon-10x、原 UserCfg | 94 / 208 s | 当时按热状态 3 的护栏中止，保留同轮记录。关闭请求后游戏一直未退出，用户授权后先 TERM，再仅结束该游戏进程。Steam 同步与 Wine 退出已确认，收尾计数标为异常退出。 |
| ④ JIT origin | 仅在隔离前缀临时换诊断 PE，保留与③相同 UserCfg 和按页失效 | 93 / 207 s | 六个调度窗与首段、VFS3、VFS4 的活体计数均保留。约 847 s 官方普通显示图仍只有白环，最新业务报告写于约 317 s。关闭后进程退出码为 0、Steam 同步完成，4 KiB 页的终化标志仍为 0。退出后读数与 64 KiB ProfileStats 成对保存在独立档，不作正常终态统计。候选 PE 与快捷方式均已按原字节恢复。 |
| ⑤ 预设原版 | oryon-10x，临时应用 `vr_profile.py apply --quad-10x` | 96 / 204 s | 约 595 s 仍是白环及同一世界加载检查点。原定 30 s 硬解帧窗因采集器相对路径错误缺测，修正后的晚期窗只验证采集器。游戏退出码 0、同步后 Wine 空闲，正常归档并恢复原 UserCfg。 |
| ⑥ 预设加 MF 缓冲池 | 与⑤相同，仅增加 `--mf-pool` | 96 / 205 s | 取得 +8/+86 s 调度窗、+20 s 帧窗和 +60 s 线程缺页窗。约 607 s 仍是白环，最后业务检查点写于约 302 s。退出码 0、Steam 已同步、Wine 空闲。验证活动 PE/原配对 Unixlib 后回装原 PE，复核原 FEX、快捷方式和 UserCfg 摘要。 |
| ⑦ 反序预设原版 | 与⑥相同，关闭 MF 缓冲池 | 94 / 未观测 | 取得 +8 s 调度和 +20 s 帧记录。收到重启指令即取消后续窗，并约在 146 s 开始关闭。退出码 0，Steam 同步、Wine 与 VR 宿主退出、恢复原 UserCfg 并验证两个原 DLL 后才发普通重启。 |

④的自编独立验证使用临时 Wine 前缀，分别执行主 EXE 运算与独立 DLL 运算。两场均得到同一 Wine PID 和计数频率的 4 KiB 与 64 KiB 正常终态，临时目录和 Wine 已清理，原注册表三项摘要不变。实机游戏的诊断 PE 映射在 Android 上没有原文件名。启动器早期版本因此报告非零，已在同轮使用原 marker、候选 SHA、同一 Android 启动身份、严格环境、两张进程映射计数页和同 Wine PID 的稳定快照重新核验。游戏进程未因验证器退出而重启。

复现⑤⑥⑦的同阶段短窗时，先同轮生成 `boot.json` 和 `watch`，将预先核验的全量硬解结果保存为 `video.json`，再启动 `python3 -B scripts/record_direct_video_windows.py "$run"`。该脚本依次在 VFS3 后约 8、20、60、86 秒尝试调度、硬解输出、线程缺页和第二个调度窗。

⑥缓冲池在设备上报告 4K NV12 长度 12,441,600 字节。一条退出后的关闭记录为 7,456 命中、1 次未命中、0 次淘汰。每条记录表示一个池自身的累计值，跨池或阶段重复报表不能相加。⑥在约 119.80–150.21 s 的已审核硬解日志记录 1,675 帧，⑦在约 116.50–146.89 s 记录 1,602 帧。⑦最后采样夹区与正常关闭助手的启动夹区可能重叠。两轮起温、实际频率、运行顺序和缓存状态没有配平，这两条硬解输出记录仅描述各自短窗，不能据此估算缓冲池引起的启动收益或游戏帧率。

⑦在进程年龄 **34.46–36.11 s** 已通过官方普通显示截图看到白环，空间截图判画面极暗。此时距离 VFS3 完成尚远。实时观测表明 Android 为 Awake 且 Winlator XR 宿主存活。早期无可确认的本轮 Direct 游戏提交或已验证的 guest XR session 记录。命令已要求休眠 2D 镜像，缺少实际缩小标志。样例日志单独证明四视图、宿主 `drawn=2100`、2,098 AHB 释放及正常销毁，样例数据不代表游戏画面。本轮未确认环是应用或运行时启动遮罩，也未证明重启能消除它。

发出一次普通重启，原 TCP ADB 连接随即断开。重启前没有有线 ADB 数据通道。接线后确认唯一 USB ADB 在线且系统启动完成，同一隔离前缀的原 UserCfg 与 FEX 摘要匹配，未发现游戏、Wine 或 VR 宿主。设备报告电量 100% 并接电，已正常待机，复核系统状态为 Asleep。后续可先做一次原版样例的独立可见画面确认，区分样例显示与游戏专有白环。样例复测和后续诊断未在本轮执行。依用户要求，只在需要测试时唤醒，结束后等游戏退出、Steam 同步和配置还原，再正常待机并复核 Asleep。仅观测自然热态与频率上限，设备实际告警优先处理。
