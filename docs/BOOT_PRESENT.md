# 启动阶段的成功 Present 间隔

`boot_present.py` 只读已保存的启动证据，测量同一个交换链中相邻的成功 `vkQueuePresentKHR` 记录。默认把 **达到 1 秒**的相邻、连续序号间隔标记为 `long_gap`，短于 1 秒标记为 `normal`。当序号跳跃时，整个间隔标记为 `sequence_missing`，包括可能的失败呈现或缺行。它们都保留在时间分布内。重复序号、倒退时间戳和损坏的完整行会使分析失败。文件末端未写完的片段无法延伸样本覆盖。

这项诊断关注成功提交的时间间隔。它不观察 API 调用次数、视频帧内容、实际显示、解码或交换链之外的活动。长间隔和记录持平都不能解释为正常提交，序号连续的长间隔也无法单独说明 CPU 或 GPU 在等什么。启动达标应使用[完整启动计时](BOOT_STAGES.md)。

## 现有对照

以下按同轮保存的时钟配对和阶段的保守共同部分计算。`post_vfs4` 可能包括资源激活、世界加载和启动 UI。hw25 `post_vfs4` 截至最早确认菜单界，hw28 截至 BOOTTIME `35771.21 s` 的最后已核验存活上界，其后为 LOW_MEMORY。未覆盖的时间不填补。

| 轮次 / 阶段 | 时钟与 Present 均覆盖（秒） | 正常间隔覆盖（秒） | 长间隔覆盖（秒） | 完整最长连续序号间隔（秒） |
|---|---:|---:|---:|---:|
| hw25 VFS4 | 238.388 | 238.388 | 0 | 0.219 |
| hw25 VFS4 后段 | 206.908 | 152.162 | 54.746 | 53.655 |
| hw28 VFS4 | 94.594 | 0 | 94.594 | 231.451 |
| hw28 VFS4 后段 | 113.513 | 4.439 | 109.075 | 231.451 |

hw28 从相邻成功序号 803 到 804 的 Wine QPC 间隔为 **231.450889 秒**（`35525.7130191` 到 `35757.1639084` 秒），同时跨过 VFS4 和后段。两行中分别只计入该阶段已对齐部分。其 VFS4 至少 16.396 秒在锚点覆盖外。hw25 的主要后段长间隔是相邻成功序号 14736→14737 的 **53.655054 秒**。两轮这些阶段内没有遇到序号缺口。hw28 的观察区间内呈现活动远少于 hw25，这是一项可能影响竞争的差异。轮次配置和工作量未受控，无法据此把挂载提速归因到呈现或硬解。

hw38 有原始 Present 和同轮进程身份，已有操作标记只提供 BOOTTIME，未找到覆盖启动时段的同轮 QPC 配对。`boot_present.py` 对它报告 `unverified_coverage`。GetTickCount64 文件名后缀没有用作转换。hw39 本轮未对齐与导出。

## 输入和时钟证据

- 传入原始 `window-present-<Wine PID>-<chain>-<tick>.csv` 和同轮 `pico_boot.py` 记录。`--scene` 使用已有采集 JSON 中的文件 SHA-256、Android PID 和首尾 start tick 来验证文件。这个 JSON 只用于身份核对，即使来自菜单采集，也不把其中的 FPS 或时间段当作启动指标。
- 如果 Present 单独导出，`--bounds` 可传受管采集或现场核验的身份记录。它需要 `schema_version: 1`、`pid`、`start_ticks`、`present_file` 和 `present_sha256`。用现成文件重新计算哈希只验证同一份导出，不能替代操作者的进程核验。hw28 采用现场确认的 Wine PID 1408，第一条成功 Present 在 QPC `35498.062742 s`，与配对的分配流后缀相符。
- `--watch` 用同轮数字轮询的第三至第四组完成标记划定 VFS4，之后可使用已有菜单证据的最早边界，或通过 `--world-end-ns` 提供已确认的 BOOTTIME 后段终点。轮询标记两侧各放宽 2 秒。没有已确认终点时，后段保持缺失。若有准确的启动标记，也可在身份记录中提供 `clock`（`CLOCK_BOOTTIME` 或 `wine-qpc-ns`）和 `stages`，含 `vfs4` 或 `post_vfs4`，各用 `start`、`end` 和 `earliest_ns`、`latest_ns`。
- BOOTTIME 阶段使用 `--clock-pairs` 传入 `window_alloc_clock.py` 已保存的配对流。校验 Android PID/start tick 和配对中分配文件的 Wine PID，与 Present 文件匹配。仅使用相邻、间距 ≤120 秒且偏移包络宽度 ≤1 秒的锚点对，截到确定在阶段内的时间，并要求有前后 Present 记录支撑。同一锚点区间内的偏移假定落在已测包络内。时间域不明、锚点间空档及末帧之后不外推。显式 QPC 界时直接使用这些已核验的同轮标记。

## 复算

```bash
p=build/benchmarks/main-menu-34462042917200
python3 -B scripts/boot_present.py build/full/hw25-complete.json \
  "$p/window-present-1340-1-33914229.csv" --scene "$p/scene.json" \
  --watch build/pages/hw25.log --clock-pairs build/full/hw25-pairs.log
p=build/eval-boot/hw28
python3 -B scripts/boot_present.py build/full/hw28.json \
  "$p/window-present-1408-1-35489654.csv" --bounds "$p/boot-present-evidence.json" \
  --watch build/pages/hw28.log --clock-pairs build/full/hw28-pairs.log --world-end-ns 35771210000000
python3 -B -m unittest discover -s tests -p 'test_boot_present.py'
```

有可诊断覆盖时进程退出码为 `0`，没有覆盖或输入验证失败为 `2`。部分覆盖只报告可信的时段，`uncovered_at_least_ns` 为相对阶段最短可能时长的未覆盖下界，序号缺失所占时间另行保留。它不构成任何启动或帧率验收结果。
