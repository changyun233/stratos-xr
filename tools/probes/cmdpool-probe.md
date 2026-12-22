# 无窗口 D3D12 命令池探针

`cmdpool-probe.exe` 是单文件 x86_64 Windows 控制台程序。它使用 Wine 前缀已有的 D3D12、DXGI 和 Windows CRT。程序枚举第一张未标记为软件的 DXGI 适配器，记录 PCI vendor/device 数字，启用侧由候选 DLL 的 INFO 日志确认 Turnip 路径。编译产物位于 `build/cmdpool-probe/`。当前固定工具链的 EXE SHA-256 为 `0cc57d3e0e971f8914512a5b37831ab96b95633f32d5eda360bd6d664aa2720c`。

在已配置候选 `d3d12core.dll`、匹配 `d3d12.dll` 与 DXGI 的测试前缀中，维持原有加载方式。两次执行使用新进程、相同 DLL、相同前缀和不同日志文件。以下是进入容器环境后的命令示例。`C:\stratos-xr` 如尚未存在，应在配置日志之前建好。

```bash
WINEPREFIX="$probe_prefix" VKD3D_DEBUG=info VKD3D_WINDOW_CMDPOOL_TRIM=0 \
  VKD3D_LOG_FILE='C:\stratos-xr\cmdpool-off-1.log' \
  wine 'C:\stratos-xr\cmdpool-probe.exe' --report
WINEPREFIX="$probe_prefix" VKD3D_DEBUG=info VKD3D_WINDOW_CMDPOOL_TRIM=1 \
  VKD3D_LOG_FILE='C:\stratos-xr\cmdpool-on-1.log' \
  wine 'C:\stratos-xr\cmdpool-probe.exe' --report
```

`--report` 在 `C:\stratos-xr` 独占创建 `cmdpool-probe-<PID>-<tick>-<retry>.csv`，实际名称通过 stderr 给出。省略该参数时将 CSV 写入 stdout。两个日志需各自独占且每次使用新的数字后缀。诊断轮保持 `VKD3D_DEBUG=info`，取消 `VKD3D_LOG_BUFFERED`。使用外层进程超时可覆盖整个 Wine 启动和阻塞的 API 调用。探针单次 fence 事件等待上限 10 秒，未证实完成时直接退出且不再碰该批对象。

## 负载和判读

- 默认用同一 DIRECT command allocator 录制并执行 96 个命令列表，随后 6 批各 4 个，再执行 96 个。每列表提交 64 个按非连续顺序访问的 4 KiB `CopyBufferRegion`。只创建两个 24 MiB 缓冲区。
- 每批在同一队列提交复制和普通 D3D12 fence signal。必须等事件且 `GetCompletedValue` 与批次值恰好相等，才释放已关闭的列表、Reset allocator 和读回验证。固定候选的队列在同一个按入队顺序处理的 fence worker 上先注册提交释放，再注册排在它之后的普通 fence signal。CSV 仍须配对 INFO 日志确认无 `pending command lists awaiting execution` 的实际 Reset 早退。
- 每批变更合成数据并逐个 32-bit 字校验。默认验证 8 批的 56,623,104 字节。CSV 分别报告填充、D3D 创建/录制/关闭、提交 API、fence 等待、释放、Reset 及回读的 QPC 纳秒。完成须有 0 退出码和最后一行 `# ok`。检查器用相同的无符号 32 位溢出规则，从该批 fence 值和已校验的字节数计算精确 `word_sum`。
- 预期关闭轮 `trim_calls=0`，启用轮确认一次 `retained=16 freed=80 pending=4 untouched=92`。这是归还给 Vulkan 的句柄数。不同运行采集的 CSV 和日志需由操作者配对，离线检查无法证明关闭侧加载了哪一份 DLL。
- `--churn` 可做固定反复突发的病理对照，首次 96 后重复 10 次「3 个低需求批次后立刻再突发」。开启侧预计 10 次归还共 800 个句柄。应分别查看低需求 Reset 和 reburst 录制耗时，检测反复淘汰的成本。默认短测和 churn 各自独立对照。
- `--witness` 每个主批次 Reset 后，在同一队列的独立 allocator 提交并完成一个 4 KiB copy。用于单独一轮 `TU_DEBUG=noconform,bos`，对比相同阶段的命令流 BO 数量和字节。BO 日志也会被主批次提交触发，不能把所有日志块都当作 witness。累计 BO 诊断和无 BO 诊断计时各自对照。Copy 只验证复制工作负载所实际使用的命令流，对图形、绘制和座舱负载的收益没有结论。

```bash
bash scripts/build-cmdpool-probe.sh
python3 -B scripts/cmdpool_probe.py on.csv cmdpool-on-1.log
python3 -B scripts/cmdpool_probe.py off.csv cmdpool-off-1.log \
  --compare on.csv cmdpool-on-1.log
python3 -B -m unittest discover -s tests -p test_cmdpool_probe.py
```

比较模式要求同一适配器标识、相同 `--churn` 和 `--witness` 模式、关闭侧在前、启用侧在后。它逐批验证各自的预期 `word_sum` 并确认两侧一致，同时输出匹配的批次数和字节数。适配器标识可能由多台设备共享，因此设备和 DLL 身份仍由执行者记录。短轮的默认工作负载可以直接比较，`--churn` 检查需要为更多回读字重新计算校验值。

宿主已完成严格编译和 PE/导入检查，以及离线检查器的合成测试。Wine 内执行、Turnip 回收字节、内存压力和耗时仍待设备对照。
