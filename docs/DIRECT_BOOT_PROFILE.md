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

沿用上面的按页失效配置，保留全部内容、联网服务、默认硬解和 GPU 转色。每次只加一个选项，未清缓存。以下是单轮筛选，频率和缓存状态没有配平。笔记本约一分钟来自用户观察，现有主机日志只有两组 VFS 且没有完整菜单计时，不能用来推算翻译开销。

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

下一步按正常轮与异常轮分开评估。正常轮先核实 FEX 代码缓存代际，再查普通工作线程在哪些翻译块或等待上消耗时间。异常轮先量化 Wine 页面保护调用，再决定是否构建同源补丁。若要测试超大核，需先有能让游戏线程实际进入包含 6–7 的调度组的受支持机制。未改写系统 cpuset、频率或温控。

## 2026-12-24 调度复查

[完整启动的 14 个采样窗口](BOOT_JIT_PROFILE.md)中，主线程只观察到 CPU 0–5。系统 task_profiles.json 的 ProcessCapacityMax 对应 TOP_APP（0–5），PicoVrForegroundCapacity 对应 VR 前台组（6–7），WINVMPerformance 和 PicoWINVMCapacity 指向 WINVM（0–7）。WINVM 空闲时没有任务，tasks 由 system 管理。应用已声明游戏和 VR，系统游戏模式仅列出 standard 和 custom。仍需验证受支持的进程分组入口和实际线程驻留。独立 shell 程序有权在 0–7 上运行，不能据此推断 Wine 继承了相同权限。未修改系统调度组、温控和频率。

## 翻译块和文件描述符读取

[MaxInst 与 evshim 实验](BOOT_FEX_EVSHIM.md)记录了游戏专用的块长配置、Android 读取候选、未命中事件采集与 Bionic 符号验证。两个启动参数都仅供显式对照。早期翻译数停滞时主线程仍在满核运行，挂载结束后的文件读取则有可测量的路径查询成本。
