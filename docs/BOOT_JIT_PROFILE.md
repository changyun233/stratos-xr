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
