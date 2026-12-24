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
