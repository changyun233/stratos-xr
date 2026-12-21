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
