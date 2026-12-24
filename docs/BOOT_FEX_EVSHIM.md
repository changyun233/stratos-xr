# Direct 启动的 FEX 块长与 evshim 读取实验

2026-12-24，PICO B3110，Steam Win32 27379955。使用独立 xuser-4、完整内容、严格 TSO、多块编译、72 FPS、4096/5120 MiB DXGI 限额、map_merge_shim、硬件 AVC 解码与 Adreno 转色。沿用 [Direct 启动测量](DIRECT_BOOT_PROFILE.md) 和 [FEX 代际分析](BOOT_JIT_PROFILE.md)。起点为 Android 游戏进程创建，终点为主菜单地球、控件和消息泵响应，包含操作间隔。缓存状态未知。两次测试前 hello_xr 均通过四视图、2100 帧、2098 次释放及正常销毁。

## 缩小 FEX 翻译块

先尝试全局 FEX_MAXINST=128。Steam 宿主在创建游戏进程前退出，90 秒等待超时。没有正常启动样本，未确认退出原因。Direct 新增的 --fex-max-inst 仅通过 FEX_APP_CONFIG 改动 FlightSimulator2024.exe，其他程序以 500 为上限。移除优先级更高的环境变量，核实游戏进程中的配置路径。启动器在游戏创建或尝试失败后恢复快捷方式，检测到并发修改时停止写入。

游戏专用 128 轮确认 Start 为 335.83–338.31 秒，主菜单 347.44–350.59 秒，消息泵 205 ms。第四组 116.5883 秒，含主执行 97.8574、系统更新 1.7624、广播 16.9675。约第 286 秒确认高通硬解输出 11,826 帧。第 337 秒系统可用内存一度降到 566 MiB。对比此前 500 上限的 oryon-jit 诊断轮，主菜单区间重叠。早期主线程平均频率约 1.90 GHz，对照约 2.23 GHz。计时不能分离频率和缓存差异。

| 窗口 | 上限 500，oryon-jit | 上限 128，oryon-10x |
|---|---:|---:|
| 约 19–35 秒的累计 IR 翻译次数 | 4080 | 4575 |
| 同期累计 JIT 计时 | 0.144 s | 0.169 s |
| 约 180 秒的累计 IR 翻译次数 | 163708 | 195546 |
| 同期生成代码体积 | 136.17 MiB | 138.04 MiB |
| 同期累计 JIT 计时 | 33.629 s | 33.169 s |
| 菜单附近样本年龄 | 349.86 s | 346.99 s |
| 菜单附近累计 IR 翻译次数 | 253640 | 320157 |
| 菜单附近全部线程累计 JIT 计时 | 64.84 s | 61.83 s |
| 菜单附近主线程累计 JIT 计时 | 16.79 s | 16.73 s |

早期两次快照之间，两轮各自的翻译数与计时均未增长。128 轮早期两个约 5 秒的窗口主线程分别运行 4.97 和 4.94 秒。缩小块长没有消除这段执行开销。JIT 计时包含并发工作和等待，不能按全部线程之和推算墙钟节省。继续保持 500。

## 核对 readlinkat 的来源

128 轮共采集 21 个窗口，13 个周期和指令窗口，8 个缓存和分支未命中窗口。每种事件使用独立的采样流，目标频率 47 Hz。事件样本分布只能在同一种事件内讨论，不能用样本数相除计算未命中率或 IPC。Perfetto 采样可能偏移到系统调用返回位置，不能推断一次系统调用的延时。

约第 226–231 秒，主线程和普通 Worker 合计 199 个周期叶样本中 35 个位于 Bionic readlinkat。约第 235–241 秒，同组线程有 81/336 个缓存未命中叶样本位于 readlinkat。上次 oryon-jit 第 224 秒附近也有 26/192 个周期样本在此。核对 ELF build ID 和动态符号的起止范围后统计。采样位置不能单独证明调用方，因此同时检查了实际加载的 imagefs 库。

设备 libevshim.so 的 SHA-256 为 b1ee8d485adafb1766d9b3d3a394fdb5f0cfb96d4410d847dedd96c96b2e763e。它在 read 中通过 snprintf 和 readlink 查询 /proc/self/fd，避免向游戏暴露 /dev/input/event*。仓库对应源码具备同样的读取逻辑。候选先在每次读取时调用 fstat，只有字符设备或 fstat 失败才走原路径检查。没有缓存 fd 编号，保留 open、ioctl 和手柄逻辑。设备自带库与源码重建库有差异，替换整个库的测试可能也受这些差异影响。

### 合成读取对照

[测试程序](../tools/android/evshim_read.c)在头显 CPU 5 上按设备原版、源码原版、候选、候选、源码原版、设备原版的顺序运行。测试进程单独设置 EVSHIM_MAX_PLAYERS=0，shell 环境没有 SDL2，控制器初始化未执行。每项预热两轮后计八轮，每轮两万次。读写配对、普通文件回绕及检查均计入线程 CPU 时间。另测无效 fd、非阻塞空读、禁止打开 event 节点和 dup2 重用。单位为 ns/次，中位数。

| 输入 | 设备原版 | 同源原版 | 候选 |
|---|---:|---:|---:|
| pipe | 2747 | 2739 | 1122 |
| eventfd | 2418 | 2412 | 799 |
| Unix socket | 3465 | 3420 | 1734 |
| 普通文件 | 2686 | 2670 | 987 |
| /dev/zero 字符设备 | 2202 | 2165 | 2521 |

与同源原版比，前四项减少约 49%–67%，字符设备增加约 16%。常规路径的额外 fstat 依然有成本。端到端收益需要单独衡量。

### 复测步骤

先按 [Direct 操作指南](DIRECT_PICO.md) 及 [FEX 安装和归档要求](FEX_PRIVATE_EXEC.md) 确认设备、xuser-4、已安装 oryon-10x 和正常空闲前缀。每轮前完成 hello_xr 并等待 Wine 退出。两项实验分别运行，沿用同一份 VR 设置。编译脚本在 build 目录应用补丁，不原地修改子模块、APK 或 imagefs。

```bash
bash scripts/build-evshim-read.sh
python3 -B scripts/xr_direct.py
# 等待 Wine 退出，选择本轮唯一的实验变量
python3 -B scripts/xr_direct.py --game-webview --10x --fex-mode oryon-10x --evshim-fast-read
# 块长实验则改用 --fex-max-inst 128 或 --fex-max-inst 500
```

沿用 [启动采样](DIRECT_BOOT_PROFILE.md) 的 boot.json、watch 和独立窗口。可选的 --misses 选择两个独立的未命中事件。--bionic-libc 验证被采样映射的 build ID 和零 load bias，只匹配公开导出函数的有效区间。报告中 main 和 worker 分列，保留匿名、其他模块和未匹配的样本。分析依赖 llvm-readelf 和 llvm-nm。原始数据留在本机私有目录。

```bash
python3 -B scripts/record_boot_profile.py --sched --memory "$run/boot.json" "$run/cycles.pftrace"
python3 -B scripts/record_boot_profile.py --sched --memory --misses "$run/boot.json" "$run/misses.pftrace"
adb pull /apex/com.android.runtime/lib64/bionic/libc.so "$run/libc.so"
python3 -B scripts/boot_profile.py --trace-processor "$TP" --bionic-libc "$run/libc.so" \
  "$run/boot.json" "$run/watch" "$run/cycles.pftrace" "$run/misses.pftrace"
```

若单独复测读取，构建产物在 build/evshim-read。将 read、base.so 和 candidate.so 推入设备上的独立临时目录。在该目录分别执行下列命令，记录全部结果再清理临时文件。设备原版作为第三组，前提是已从同一台设备核验并复制该版本。

```bash
EVSHIM_MAX_PLAYERS=0 LD_PRELOAD="$PWD/base.so" taskset 20 "$PWD/read"
EVSHIM_MAX_PLAYERS=0 LD_PRELOAD="$PWD/candidate.so" taskset 20 "$PWD/read"
```

### 游戏内验证与局限

--evshim-fast-read 保持 MaxInst 500，在本次快捷方式中仅替换 evshim 路径，保留其他预加载库及其顺序。启动后核对进程映射，确认候选存在且原版没有重复映射。快捷方式已自动恢复，未覆盖 imagefs。比较主线程和普通 Worker 合计样本，未按进程汇总其他线程。窗口均为约五秒，按进程实际年龄列出。

| 起始年龄 | 读取实现 | 事件 | 样本总数 | readlinkat | fstat |
|---|---|---|---:|---:|---:|
| 约 224 秒 | 原版，oryon-jit，500 | cpu-cycles | 192 | 26 | 0 |
| 226.3 秒 | 原版，oryon-10x，128 | cpu-cycles | 199 | 35 | 0 |
| 225.3 秒 | 候选，oryon-10x，500 | cpu-cycles | 206 | 0 | 8 |
| 235.5 秒 | 原版，oryon-10x，128 | cache-misses | 336 | 81 | 0 |
| 234.1 秒 | 候选，oryon-10x，500 | cache-misses | 243 | 0 | 10 |

这些窗口支持过滤路径的局部改善。约 250 秒之后仍有 readlinkat 样本，其他调用来源和设备检查仍然存在。前两次原版配置分别带有代际标记和不同块长，不能据此确定独立的整轮速度变化。作为同一 DLL、同一块长的历史参考，原版 oryon-10x 第四组为 114.2818 秒，该轮挂载后窗口在第 244 秒，比上述热点晚，仅 1/175 个周期样本命中 readlinkat。

候选第四组为 115.2518 秒，主执行 96.7540 秒、系统更新 1.7836 秒、广播 16.7139 秒。第 225 秒附近，主线程在由普通 Worker 唤醒前累计睡眠约 1.23 秒，主线程运行约 2.39 秒。仅减少路径查询无法消除等待，唤醒关系也不能用于推算所等任务的完整处理时长。

22 个窗口均通过采样质量检查。约第 279 秒核验高通 AVC 已输出 11,393 帧。第 325.34–327.60 秒确认 Start，首次按键后仍看到开始按钮，第二次按键后确认地球和完整菜单控件。进程创建至确认主菜单为 **351.22–353.96 秒**，消息泵响应 18 ms。第 337.11 秒游戏 PSS 约 1726 MiB，SwapPss 约 5120 MiB，系统 MemAvailable 在相邻的第 336 秒轮询为 1104 MiB。三者分别统计。未进入飞行，未验证实体手柄和震动。

保留原版默认配置。此次改善集中于一个短窗口，字符设备成本上升，整个启动时间没有可确认的下降。下一次实验应优先量化第一个满核阶段的分支与访存依赖，以及第四组后普通工作线程完成任务到唤醒主线程之间的延迟。未改变包清单、登录流程、同步后端或系统调度策略。
