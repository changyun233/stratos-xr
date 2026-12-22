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

### 已归还的 scratch 缓冲

叠加在普通分配诊断上的 [scratch 观测补丁](../patches/vkd3d-proton/window-scratch-stats.patch) 使用独立的 ARM64EC DLL。重复构建核对标记和固定 SHA-256 `00cfa5c3397e5a09283f342bc60e8d2c9074db89146c09fca7e2e88acf078f9c`，产物位于 `build/window-scratch-stats/d3d12core.dll`。

```sh
bash scripts/build-window-alloc-stats.sh --scratch-stats
bash tests/window-scratch/test.sh
CC=clang SANITIZE=1 bash tests/window-scratch/test.sh
python3 -B scripts/window_1080.py install --scratch-stats --alloc-stats --pace --wsi
python3 -B scripts/window_1080.py launch --scratch-stats --alloc-stats --pace --wsi
```

两次命令均需使用上述完整开关。该模式使用普通计费和 WSI，与 `--extend-pace`、`--tail-pace`、`--gpu-queue`、`--control`、`--four-images`、`--blit-timing`、`--sync-normal` 和两种 Turnip 算法实验互斥。诊断沿用临时的 `VKD3D_WINDOW_ALLOC_STATS=1`。恢复普通分配诊断时重新执行 `install --alloc-stats --pace --wsi`，需要原始 DLL 和画质时使用 `restore`。

私有目录的 `window-scratch-*.csv` 与同后缀的 `window-alloc-*.csv` 配对。前者保留独立时间戳，`alloc_sample` 指向父流样本。分别记录 storage、indirect、uniform 已归还可重用块的数量、底层分配字节、各自峰值、重用次数和成功新建次数。将同一行的三个 `*_idle_B` 相加可得该次快照的闲置分配字节。字节以 `VkDeviceMemory` 声明尺寸计量，不能换算为物理驻留。超过池上限或尺寸不符的块保持原销毁行为。

现有成功 Present 导出时，普通样本至少相隔五秒，池锁繁忙则跳过。正常销毁后的 `final=1` 行将当前闲置量清零，异常退出可能缺这一行。采集使用现有同步诊断写入，样本所在帧的耗时可能受影响。

### Vulkan 命令池的高水回收对照

[命令池补丁](../patches/vkd3d-proton/window-cmdpool-trim.patch) 叠加在普通 scratch 诊断版上，沿用 alloc、scratch、WSI 日志及缓存键。优先使用已准备的 scratch 源树和固定哈希 DLL。若本机尚未准备，先按上节构建 scratch。下例使用已安装的 lifetime FEX 基线。使用 view 基线时在两轮均省略 `--fex-lifetime`。

```sh
bash scripts/build-window-alloc-stats.sh --cmdpool-trim
bash tests/window-cmdpool/test.sh
CC=clang SANITIZE=1 bash tests/window-cmdpool/test.sh
python3 -B scripts/window_1080.py install --cmdpool-trim control --scratch-stats --alloc-stats --pace --wsi --fex-lifetime
python3 -B scripts/window_1080.py launch --cmdpool-trim control --scratch-stats --alloc-stats --pace --wsi --fex-lifetime
python3 -B scripts/window_1080.py launch --cmdpool-trim trim --scratch-stats --alloc-stats --pace --wsi --fex-lifetime
```

两轮使用同一份 `build/window-cmdpool-trim/d3d12core.dll`，SHA-256 为 `35be216bca167d5ac4058a0988c6764ac082154e001c19ead8c5a4ff2aaf36a7`。两轮之间正常退出并沿用原有托盘、硬解和 GPU 色彩选项。`control` 和 `trim` 分别为本轮临时快捷方式添加 `VKD3D_WINDOW_CMDPOOL_TRIM=0` 和 `=1`。保存的快捷方式和容器环境保持原样。开关需完整指定，并拒绝既有环境覆盖、其他 FEX 候选和会改变图形或诊断条件的实验。恢复 scratch 时执行 `install --scratch-stats --alloc-stats --pace --wsi`，保留原 FEX 基线选项。原来的 `restore` 仍可恢复初始库和画质。

只有 Turnip 且设备提供 `vkTrimCommandPool` 才启用。原生池 Reset 成功、GPU 引用结束且 allocator 未标记失败时，每个池独立判断。在三次低用量 Reset 后，若入口仍有至少 64 个此前未再领取的旧句柄，归还旧句柄并保留最近的 16 个，随后对当前池调用一次 Vulkan trim。没有新增队列等待。若现有 vkd3d 日志级别为 `info`，启用时出现 `Window command pool trim enabled.`，实际回收时出现保留、归还、pending 和未再领取的句柄数。

宿主模型的 96 句柄对照中，control 保留 96 个，trim 保留 16 个且归还 80 个。恢复原突发规模时，有效 trim 的模型需重建 80 个。句柄数量不能换算为实机内存字节。应结合相同阶段的驻留、SwapPss、帧尾及突发恢复延迟判断实际收益。

### CPU 可访问的纹理副本

[纹理副本观测补丁](../patches/vkd3d-proton/window-texture-shadow.patch) 使用普通 scratch 诊断及 lifetime FEX 基线。先准备上节的普通 scratch 构建，再生成 `build/window-texture-shadow/d3d12core.dll`。构建和启动前均校验 SHA-256 `df2e4658f0ce0dcb2cec85bb4539c0867006338f6a03f167c6e533d5a13da5ca`。已有图像布局、Vulkan 同步、渲染和缓存键保持原样。

```sh
bash scripts/build-window-alloc-stats.sh --texture-shadow
bash tests/window-texture-shadow/test.sh
CC=clang SANITIZE=1 bash tests/window-texture-shadow/test.sh
python3 -B tests/window-texture-shadow/check-layout.py
python3 -B scripts/window_1080.py install --texture-shadow --scratch-stats --alloc-stats --pace --wsi --fex-lifetime
python3 -B scripts/window_1080.py launch --texture-shadow --scratch-stats --alloc-stats --pace --wsi --fex-lifetime
```

安装和启动要求上述完整开关。与命令池回收、其他 FEX 候选及其他改变图形条件的试验互斥。可继续使用原有托盘、硬解、GPU 色彩和转换元数据选项。仅在当次临时快捷方式添加 `VKD3D_WINDOW_TEXTURE_SHADOW=1`，并沿用 `VKD3D_WINDOW_ALLOC_STATS=1`。预先存在的环境覆盖会被拒绝。恢复时执行 `install --scratch-stats --alloc-stats --pace --wsi --fex-lifetime`，或运行原有 `restore` 恢复初始库及画质。

使用相同后缀的 `window-texture-shadow-*.csv` 与 `window-alloc-*.csv` 配对。输出在第一次成功 Present 时写入，后续最多每五秒写一次，忙时可跳过。正常设备清理再写 `final=1`。缺少 CSV 不能表明未命中。

| 字段 | 口径 |
| --- | --- |
| `timestamp_ns`, `alloc_sample`, `final` | 该快照时间、本设备父 alloc 行序号、正常清理标记 |
| `live`, `peak_live`, `created`, `retired` | 实际以 committed 路线成功建立 image 和 shadow 的唯一对象数、同时存活峰值、累计创建和累计销毁数。正常清理后 `live=0` |
| `image_B`, `shadow_B`, `both_B` | 两部分当前请求或子分配尺寸，`both_B = image_B + shadow_B`。同一对象的接口查询与重复拷贝不增加对象数 |
| `dedicated_B` | 上述对象的独立 `VkDeviceMemory` 声明字节。共享 chunk 的完整容量不会反复归给各切片 |
| `peak_image_B`, `peak_shadow_B`, `peak_both_B`, `peak_dedicated_B` | 分别保留对应数值的历史峰值，两项独立峰值不一定同刻发生 |
| `recorded_regions`, `recorded_known_B`, `recorded_unknown_regions`, `recorded_B_saturated` | 合并后真正录制的 GPU→shadow 区域累计数、由最终 mip 或 plane 块尺寸算出的有效载荷累计字节、无法精确计算的区域数、字节计数饱和标记 |

录制量可能因命令丢弃或重复提交而异于执行量。拷贝字节不包含 pitch、对齐和驱动内部流量。纹理存活量不等于物理驻留。相同阶段的 `peak_shadow_B` 若显著低于期望节省量，应先排除这一方向。宿主测试从真实录制函数观察到 5 个目标区域、已知 1012 B、未知 2 个区域，未测设备上的命中率。

### 离线分配和压力对照

`window_budget.py` 继续按文件偏移分析旧版逐笔预算日志。新 [window_alloc_report.py](../scripts/window_alloc_report.py) 使用分配诊断 CSV、同轮系统压力日志和 PICO 启动记录。它复用现有 CSV 校验器。保留分配 CSV 原始文件名，按一个 D3D12 设备流单独分析。首轮或运行中的本地快照都可读取，尾部未结束的行会标记并忽略。

```sh
python3 -B scripts/window_alloc_report.py window-alloc-1388-1-30099000.csv pressure.log pico.json \
  --clock-anchors anchors.json > alloc-report.json
```

分配 CSV 的时间来自 Windows 的 `QueryPerformanceCounter` 和 `QueryPerformanceFrequency`。vkd3d 将计数器换算为整数纳秒。PICO 压力日志的 `/proc/uptime` 和启动记录属于 `CLOCK_BOOTTIME`。Wine 在本地源码中优先用 `CLOCK_MONOTONIC_RAW` 为 QPC 提供时基。在无法直接证明实际换算关系时保留两个独立时钟。文件名中的 tick 和两个日志数值相近均不足以对齐。

采集侧可在同一 Wine 会话运行无窗口 QPC 探针。只输出一次同步读取的计数器，按 [idle 探针](../tools/probes/idle-window.c#L107)的整数公式换算纳秒。一次锚点以前置 `pico_boot.py --clock` 结果的 `observed.earliest_ns`、同步 QPC 结果、后置 `--clock` 结果的 `observed.latest_ns` 构成。前后复核目标的 Android PID、启动 tick 和 Wine 会话。不要用事后读取分配或呈现日志的时间当作同步 QPC 采样。建议加载期间每 30–60 秒取一组。最早的锚点可以晚于第一条分配记录，已有两个可靠锚点即可分析局部区间。

`anchors.json` 的版本 1 字段如下。示例数值与摘要占位符需用同轮结果替换。摘要按提交给分析器的本地副本全部字节计算。压力日志为全机数字，源文件没有 PID。文件名、摘要和进程身份用于复核采集侧提供的同轮关系。

```json
{
  "schema_version": 1,
  "alloc_clock": "wine-qpc-ns",
  "pressure_clock": "CLOCK_BOOTTIME",
  "pid": 30658,
  "start_ticks": 3005574,
  "alloc_file": "window-alloc-1388-1-30099000.csv",
  "alloc_sha256": "<allocation snapshot SHA-256>",
  "pressure_sha256": "<pressure snapshot SHA-256>",
  "anchors": [
    {"qpc_ns": 30108000000000, "boottime": {"earliest_ns": 30108000000000, "latest_ns": 30108030000000}},
    {"qpc_ns": 30148000000000, "boottime": {"earliest_ns": 30148000000000, "latest_ns": 30148030000000}}
  ]
}
```

- 相邻锚点最多相隔 120 秒，偏移包络默认最多 0.1 秒。分别可用 `--anchor-gap` 与 `--max-offset-width` 调整。保留整个偏移包络，不拟合偏移，也不外推到首尾锚点之外。区间内未观测到的时钟跳变仍是限制。时钟明显漂移或采集停顿时应重取更密的锚点。
- `allocation.events` 给出总峰值、各类峰值和计费耗尽首次可见的前后 QPC 采样界。首行已出现的事件缺少下界。最后一次等待返回由生产者直接记录 QPC，可单独定位。耗尽位表示某个计费上限已到，具体上限未由 CSV 区分。累计等待毫秒可能跨线程重叠，不能代替墙钟。`unmatched_frees` 非零提示账本归因存在不一致。
- `alignment.windows` 只保留可靠锚点和未中断分配观测的交集。压力统计只使用时间界完整落在安全交集内的样本。局部窗口列出实际采到的分配行及它们的最大存量。累计峰值仍可能发生在窗口开始前。事件跨过分配空档时只保留宽界。分配及压力的空档阈值默认均为 2.5 秒，可分别用 `--alloc-gap` 与 `--pressure-gap` 调整。系统累计计数的差分不会跨过空档、重置或缺项。
- 缺少可靠锚点或共同覆盖时，返回码为 2，JSON 仍保留独立的 QPC 分配统计及 BOOTTIME 压力统计。局部对齐成功时返回码为 0，窗口之外的事件和被剔除的锚点区间仍可查。明确分配与导入字节反映 Vulkan 账本，系统压力读数反映全机。两者无法直接换算为游戏的物理内存或推定 LMKD 原因。

### 用独立托盘程序采集配对时钟

只在已授权的独立 Steam 测试容器中启用。测试构建为 `ClockStratosTray.exe`。它沿用原来的半秒检查周期，只有读到新请求才查询 QPC 并向同轮新建的应答文件追加 8 字节小端纳秒值。普通 `StratosTray.exe` 不含此功能。每个请求由 Android shell 读取前后的 `/proc/uptime` 括住。应用自身只读写私有目录。脚本核对游戏持有的分配文件、创建 tick、托盘打开的请求和应答文件、序号和完整行。采样失败时停止，已有完整记录可用于局部分析。导出会再次核对分配 CSV 的设备号和 inode。压力日志由调用端从本轮同 PID 的监视器提供。

```sh
bash scripts/build-window-tray.sh clock
python3 -B scripts/window_1080.py install --pace --wsi --alloc-stats --fex-lifetime
python3 -B scripts/window_1080.py launch --pace --wsi --alloc-stats --fex-lifetime \
    --steam-tray --tray-clock --gpu-color --conversion-meta
# 取本次游戏进程的启动 JSON、分配 CSV 原文件名以及同轮的全机压力日志
python3 -B scripts/window_alloc_clock.py "$boot" "$pairs" capture "$name" --samples 18 --interval 30
python3 -B scripts/window_alloc_clock.py "$boot" "$pairs" export "$pressure" "$new_directory"
python3 -B scripts/window_alloc_report.py "$new_directory/$name" "$new_directory/pressure.log" "$boot" \
    --clock-anchors "$new_directory/anchors.json" --max-offset-width 0.8
```

此采样方式有至多一个正常托盘轮询周期及两侧进程调度、文件检查等额外延迟。上例仅用于观察多秒压力事件，显式采用 0.8 秒的最大偏差包络。收到较宽样本或时钟跳变时仍会拒绝对齐。不能据此判定某帧中的事件顺序。去掉 `--tray-clock` 后启动相同托盘对照即可停用时钟应答。两个独立可执行文件均按各自的 SHA-256 校验。

### 2816 MiB 节流终点对照

本轮对照在分配诊断版叠加 [2816 MiB 终点补丁](../patches/vkd3d-proton/window-pace-2816.patch)。计费区间为 `[480, 2816)` MiB，仍采用每秒 96 MiB、64 MiB 突发额度、单次最多 750 ms、累计最多 20 秒。计费截止与 `pace_exhausted` 共用同一个上限。诊断 CSV 格式、各类分配计数和 paced WSI 的着色器缓存键保持原配置。

```sh
bash tests/test-window-pace-2816.sh
bash scripts/build-window-pace-2816.sh
sha256sum build/window-pace-2816/d3d12core.dll
```

ARM64EC 产物的 SHA-256 为 `810315fe0c350ae5025d08b115945b6b0e3565465584debb278a5fcf299cf0ca`。安装和启动对照时，在既有参数中同时使用 `--extend-pace --alloc-stats --wsi --pace`。下一轮基线的安装和启动沿用 `--alloc-stats --wsi --pace`。

hw25 在普通成功分配累计 478.4–2144.8 MiB 之间缺少 54.156 秒的分配快照。此间已耗尽原来的 2048 MiB 字节计费范围，共发出 13.576 秒请求等待。进程年龄 503.91 秒时，系统可用内存已降到 490 MiB，早于最后一次等待完成。确认耗尽之后的 6.15 秒内，最低可用内存为 466 MiB，直接扫描计数增加 3018，换出计数增加 406281。新终点可使用更多尾段请求，若预约前缀相同，请求等待最多额外 6.424 秒。该数值是累计请求额度，墙钟开销、系统压力及能否更快到达菜单仍需同条件实测。

### 后段的分配速率对照

```sh
bash scripts/build-window-pace-tail.sh
bash tests/test-window-pace-tail.sh
SANITIZE=1 CC=clang bash tests/test-window-pace-tail.sh
python3 -B scripts/window_1080.py install --fex-lifetime --alloc-stats --tail-pace --pace --wsi
python3 -B scripts/window_1080.py launch --fex-lifetime --alloc-stats --tail-pace --pace --wsi \
    --steam-tray --tray-clock --gpu-color --conversion-meta
```

沿用 2816 MiB 终点和 480 MiB 起点。累计普通直接申请的前 1536 MiB 适用原来的 96 MiB/s，后续按 32 MiB/s 计费。跨界请求分别计费，两段共享末尾 64 MiB 的突发额度。单次等待仍不超过 750 毫秒，累计请求等待上限从 20 秒提高至 60 秒，极密的前段请求也可能受上限变化影响。分配计数包含尝试申请的字节。算法没有提高显存预算、修改资源质量或跳过同步。导入及分块分支保持原样。

预约后释放预算锁与计数锁再等待。调用线程的上层依赖仍可能受影响，等待总和不能直接视为启动延迟。只作为独立候选。调用两次时把 --tail-pace 都替换为 --extend-pace 可复测相同终点的原速率。省略两者则用原 2048 MiB 计费区间。仍需先正常退出并核对云同步和空闲状态。

### 复核同一轮暂存池数据

在已核对的同一 Wine PID、计数流编号和创建 tick 下，先导出 scratch，再导出 alloc。两份文件保留原名。后写入的 scratch 行引用已写入的父序号。若父文件更早截断，尾部子记录将找不到父行。

```sh
python3 -B scripts/window_scratch_report.py "$folder/window-scratch-$suffix.csv" \
    "$folder/window-alloc-$suffix.csv" --last-seconds 60
```

工具核对后缀、QPC 顺序、计数与结束标记。仅将同一行的 storage、indirect、uniform 当前闲置字节相加，再从非结束快照中找最大值。独立各池的累计峰值可能来自不同时间。尾窗从导出数据末端往回计算；没有销毁记录时，进程后续可能仍在分配。未配对父序号、长采样空档、尾部残行和缺失的结束状态均单独保留。样本间可能出现短峰值，不能把此数字当作全部 GPU 映射的回收上限。
