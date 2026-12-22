# 普通窗口 VMA 内存分组

[采集脚本](../tools/android/window-vma-groups.sh) 在已核对的独立调试前缀内读一次 `smaps`。传入 Android 游戏 PID，第二个参数可固定当天已确认的进程启动 tick。Steam 和 helper 按已知测试启动目录、应用 UID 及采集前后的进程创建时刻匹配。脚本不读取进程环境、内存内容、账号或映射文件内容。

```sh
adb shell -T run-as com.winlator.cmod sh -s "$GAME_PID" "$START_TICKS" \
  < tools/android/window-vma-groups.sh
sh tests/test-window-vma-groups.sh
```

输出仅含固定类别、权限、匿名尺寸桶与统计量。每个进程的 `class=total` 是单次采样总量。各 helper 的 `instance` 是样本内序号，后续采样进程集合变动时不能按序号追踪。同组的 RSS、PSS、SwapPss、Anonymous、Shared_Clean 或 Private_Dirty 只要有一个 VMA 缺该字段，就以 `-` 表示。进程在采样中退出或无法验证时会被跳过。

- 对带有明确内核标签的匿名区单列 `scudo_primary_named`、`scudo_secondary_named`、`libc_malloc_named` 和 `thread_stack_tls_named`。后者仅匹配数字线程号且不输出编号。和旧版比较时应将这四类并回 `anon`。有标签的 PSS 包含正在使用的对象，不能当作可回收量。缺少标签时也不能据此排除分配器的影响。
- 匿名分类保留所有权限，含 `rw-p`、`r--p`、`r-xp`、`rwxp` 和仅保留地址空间的 `---p`。精确桶包括 FEX 常见的 JIT 主区、完整代尺寸和 272 MiB 预留形状。guard 是紧邻、零 RSS、无权限的 4 KiB 匿名 VMA。尺寸、权限和 guard 只构成候选证据。起止相同、Size 为零且所有已见内存计数为零的空条目跳过并断开邻接。
- `fex_jit_named` 与 `fex_lookup_named` 依据 FEX 公开源码中的固定 VMA 名称。名称可能缺失。文件支持的已知开源库候选按受限路径与文件名归类，其他文件、设备、shmem 分开显示。文件 VMA 的 `anon_rss_kib` 可能包含私有写时复制页，不能用来拆分该组 PSS。RSS、共享干净页、PSS 和 SwapPss 的口径不同。压缩交换的物理内存成本也不能从 SwapPss 直接换算。
- 不同 PID 的读取有先后。内核在 `smaps` 读取期间仍会更新映射和分摊，比较不同加载阶段时应保留进程数和完整覆盖。优先在少数已确认里程碑采一次，避免高频扫整组页表。

## 现有证据给出的优先顺序

hw28 在最低约 381 MiB 可用、系统换出约 231 万页后遭遇 LOW_MEMORY。hw30 的一个挂载样本中，游戏 PSS / SwapPss 为 3,310,034 / 1,025,556 KiB，六个 helper 合计为 422,968 / 1,971,380 KiB。hw30 后续也因低交换空间和频繁换页被回收。helper 的换出量值得优先分解，但这些进程总量无法区分只读镜像、匿名可写缓存、JIT 与驱动分配。[既有报告](../perfetto_analysis_report.md#hw28-延长节流首次进入世界加载)

Wine 的通用 PE 分节加载已优先尝试文件支持的私有写时复制映射。设备页和偏移对齐不符、映射不可用或部分介质条件会走现有读取回退。重定位、私有写入及尾页仍需保留原语义。既有文件页共享实验只处理一个已经验证过的 CEF 版本和它的固定范围，不能用于归因未知匿名 VMA，也不应套到其他二进制。若样本显示 helper 的大幅换出主要在匿名只读区，独立开源 PE 测试可以量化 Wine 默认文件映射和匿名回退的差值，再考虑是否值得继续。[Wine 映射实现](../external/Proton/wine/dlls/ntdll/unix/virtual.c#L2590) · [既有文件页实验范围](PHASE1.md#独立窗口容器的文件页共享)

FEX lifetime 版已经在所有者析构时归还 BlockLinks slab。此前 hw23 的废弃分配估算峰值约 9.14 MiB，按 272 MiB VMA 形状筛出的候选当时仅约 49 MiB 的 PSS 加 SwapPss。该样本不能当成 hw28/hw30 的上界，但已知量级不支持先改索引。FEX 查找表的大预留也不等于实际负担。先用当前分组分辨 helper 的匿名可写、只读和代码形状，再根据实际 PSS 与 SwapPss 选择验证目标。[FEX 生命周期和统计](WINDOW_TRANSLATION_MEMORY.md) · [hw23 分配记录](../perfetto_analysis_report.md#hw23-实机链接索引统计及两场景对照)
