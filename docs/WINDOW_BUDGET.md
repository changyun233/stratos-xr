# vkd3d 数字内存日志和系统压力对齐

离线读取 [window-budget.sh](../tools/android/window-budget.sh) 的数字快照、带 `--budget` 的压力日志以及同轮 PICO 启动记录。分析过程中无需连接设备。保留同一次导出的数字快照，不拼接多次完整导出。

```sh
python3 -B scripts/window_budget.py build/full/hw9-budget.log build/full/hw9-pressure.log \
  --boot-record build/full/hw9.json --expect-truncation 8778 2601
python3 -B -m unittest discover -s tests -p 'test_window_budget.py'
```

工具使用压力采样中最后一次可见的 inode 变化或长度回落划分日志。hw9 的同 inode 截断从 8778 字节降到 2601 字节，与 uptime 22130.24–22131.27 秒的两个采样对应。该区间约为进程启动后 54.17–55.22 秒。截断前的长度仅作为时间下界，旧日志内容不计入。每次增长只归属行末偏移落在 `(旧长度, 新长度]` 的完整行。未观测到日志起点时，首段没有时间下界。

- `windows` 给出每段文件采样端点、匹配行、已观察到的每种类型存量、堆查询结果和分段压力。固定长度的时间也保留，便于检查回收是否持续。应用内记录长度早于同轮 uptime 采样，日志也可能缓冲，偏移只能定位观测区间。
- `observed_in_pressure_prefix` 汇总压力已读到的文件前缀。`numeric_export_summary` 还包括已导出但压力未提供长度上界的行。每种类型的 `total_mib` 是 vkd3d 记录的整数 MiB 存量。最大申请只统计导出器保留的成功申请，以 KiB 计，释放大小未知。堆行的 `total_mib` 是堆容量，`budget_mib` 和 `usage_mib` 是该次驱动查询值。导出器没有内存类型到堆的映射，也没有可用于拆分设备的标识。
- 数字导出提供的最后一个匹配行偏移是可确认的覆盖下界。更大的 raw 长度可能来自被过滤的行、尚未导出的行或在写行，这些字节标为覆盖不足。读取增长中的文件会忽略末尾未完成行。缺少 inode/长度或采样间隙超过默认 2.5 秒时单列时间不确定性，系统计数跳变和缺值不跨区间相加。

hw9 的 13031→13965 字节区间约为进程年龄 78.17–79.24 秒。类型 0 报告一次释放和一次 32536 KiB 的成功申请，期间堆 0 的使用量由 245 增至 272 MiB，系统直接扫描增加 11242，`allocstall` 增加 145，可用内存从约 2282 降至 1031 MiB。随后在文件长度仍为 13965 字节时继续观察到大量换出。系统计数是全设备范围，时间相邻不足以把压力归因于这次分配。

## hw9 末段

完整快照的末条匹配行与压力日志最后一次文件长度均为 36031 字节。共看到 100 次成功申请，累计 1236.332 MiB。类型 0 和 1 的最后一条存量分别为 983 和 24 MiB，最大成功申请分别为 65600 和 16384 KiB。堆 0 最后记录容量 11550 MiB、预算 1121 MiB、使用 1031 MiB。最后存量是日志中的最后值，进程终止后的释放量未由此记录。

| 文件长度变化（字节） | 有效跨度 | 成功申请（次数 / MiB） | 直接扫描 / allocstall | 换出计数增量 | 可用内存（MiB） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 16612→16612 | 80.89 秒 | 0 / 0 | 192 / 3 | 210189 | 931→483 |
| 16612→20787 | 1.05 秒 | 16 / 180.059 | 640 / 5 | 2142 | 483→478 |
| 20787→36031 | 1.14 秒 | 43 / 450.023 | 3139 / 29 | 143827 | 478→281 |
| 36031→36031 | 3.14 秒 | 0 / 0 | 0 / 0 | 389571 | 281→4762 |

末两批申请所在观测窗覆盖进程年龄约 548.18–550.39 秒。GfxTotal 在前一段固定长度的 80.89 秒内保持约 2009 MiB，可用内存已经下降到约 483 MiB。随后两批增长中，GfxTotal 升到 2209、2642 MiB，堆 0 使用量由 401 升到 581、1031 MiB。第二批同窗的文件与匿名 refault 分别增加 50882、6660。固定长度只表示未观察到匹配的新日志，无法排除其他分配。图形内存与回收值也不能相加估算游戏占用。

同轮独立 Android LMKD 记录在 03:37:35.584 出现 `POLICY_SWAP_THEN_KILL`、`adj 0`，03:37:37.385 报告 `thrashing 60%`、`805392 kB < 838860 kB` 并关闭 `com.winlator.cmod`，进程于 03:37:39.709 终止。LMKD 的内部低交换空间指标与上述采样的全局 `SwapFree` 使用不同口径。时间重合说明后两批申请落在高压力阶段，无法据此确认哪一笔申请触发 LMKD，也无法确认延后它们会避免终止。

## 分配节流的日志估算

```sh
python3 -B scripts/window_budget.py build/full/hw9-budget.log build/full/hw9-pressure.log \
  --boot-record build/full/hw9.json --expect-truncation 8778 2601 --pace-replay
```

使用 [候选补丁](../patches/vkd3d-proton/window-pace.patch) 的整数欠额算法。累计请求仅对 `[480, 2048)` MiB 的重合部分计费，速率为 96 MiB/s，突发额度为 64 MiB。大额重合部分全额计入，睡眠以毫秒向上取整，每次上限 750 ms，累计上限 20 秒。候选只在普通独立申请处等待，不对导入宿主内存或 `NO_FALLBACK` 分块池建块计费。

本次重放把所有成功日志行视为可计费申请，同一文件增长窗内的请求统一在右端样本到达并按日志顺序串行处理。日志未保留调用点、线程、被排除分支或失败尝试，单笔提交时间也无从恢复。该模型按日志只计 756.332 MiB，未触及累计 2048 MiB。五笔成功申请略高于 64 MiB，其中四笔与计费窗重合，跨过 480 MiB 的第一笔只计重合部分。

- 年龄约 430.6 秒的首批计费请求产生 649 ms 请求睡眠，末两批分别产生 1209 和 4688 ms。
- 合计 56 次非零请求睡眠，累计 6546 ms，单次最大 667 ms，两项上限均未触及。串行模型中，末次申请完成等待的时点比其原始右端代理晚 4757 ms。
- 这些时长描述同一模型下申请入场可被摊开的幅度。实机可能有并行睡眠，启动额外耗时、内存低点和 LMKD 结果仍需实测。重放只用内存日志，候选仅在分配路径等待，画质和帧生成配置沿用原场景。

### 在独立测试容器中复测

仅在客户端和游戏均已正常退出后安装。保留既有 1080p 配置和着色器缓存。该开关只写入单次启动使用的临时桌面项。未传选项时，安装器仍使用原常规呈现版本。要求真实硬件 AVC 解码，格式诊断独立可选。

```sh
bash tests/test-window-pace.sh
bash scripts/build-window-pace.sh
python3 -B scripts/window_1080.py install --pace
python3 -B scripts/window_1080.py launch --pace --memory-trace --conversion-meta
```

私有图形日志中检查 `Window allocation pacing enabled.`，按 `Window allocation wait` 的累计毫秒数核对实际请求。多个线程可同时等待，累计请求值不能替代墙钟。实验结束后，在游戏正常关闭、同步完成、容器空闲时执行 `python3 -B scripts/window_1080.py install` 恢复 1080p 对照版本。若要恢复首次安装前的 DLL 和画质配置，使用 `restore`。安装和回退都核验二进制哈希。

## 分配诊断 CSV

[分配诊断补丁](../patches/vkd3d-proton/window-alloc-stats.patch) 叠加到 paced WSI 版本。离线构建产出 `build/window-alloc-stats/d3d12core.dll`，SHA-256 为 `04877b0c4d7ddfe3a86b43e6b51ffddadb67d1aaa490228c604a2256854c3c6b`。构建及安装校验哈希和标记，沿用 paced WSI 的着色器缓存键。

```sh
bash tests/test-window-alloc-stats.sh
CC=clang SANITIZE=1 bash tests/test-window-alloc-stats.sh
bash scripts/build-window-alloc-stats.sh
```

在已有 1080p 测试容器中，待游戏退出且容器空闲后安装。安装和启动都要求显式选择以下三项。只有本次启动使用的临时桌面项注入 `VKD3D_WINDOW_ALLOC_STATS=1`。启动器会拒绝容器或源桌面项中的诊断环境覆盖。

```sh
python3 -B scripts/window_1080.py install --alloc-stats --pace --wsi
python3 -B scripts/window_1080.py launch --alloc-stats --pace --wsi
```

仅导出前缀私有目录 `C:\stratos-xr` 中本轮对应的 `window-alloc-*.csv`。每个 D3D12 设备独立创建数字 CSV，文件名含 Wine PID、序号和单调 tick。读取已经导出的本地副本。正常销毁写出最后一行，可用 `--require-final` 验证。

```sh
python3 -B scripts/check-window-alloc-stats.py /path/to/window-alloc-capture.csv
python3 -B scripts/check-window-alloc-stats.py --require-final /path/to/window-alloc-capture.csv
```

- `ordinary_*` 统计普通 Vulkan 内存，宿主导入失败后实际成功的普通回退也记在这里。`chunk_*` 统计分块池的 Vulkan 底层内存，块内范围共享这份存量。`import_*` 统计成功导入的声明字节数。每类有成功及释放的累计次数、累计字节、当前字节和峰值，总峰值按同时存量计算。
- `pace_pending` 是已开始且尚未记录 `Sleep` 返回的等待数。`pace_exhausted=1` 表示计费容量或累计等待上限已经用完，之前开始的等待仍可能在途。`pace_last_finish_ns` 与样本 `timestamp_ns` 使用同一个单调时钟。累计毫秒是请求等待时间。
- 成功 Present 最多每秒写一行，正常销毁写出最终快照。两个样本之间的短暂峰值由累计峰值保留。若成功 Present 中断，后续采样或正常销毁才会补出这段的累计数。分配路径只更新计数。这些数字描述显式 Vulkan 内存大小，物理驻留仍用设备侧数据核对。

采集结束后在空闲容器中执行 `install --pace --wsi` 切回原 paced WSI 版本，或执行不带选项的 `install` 切回常规 1080p 版本。`restore` 使用已校验的原 DLL 和画质备份，即使本地诊断构建目录已移除。
