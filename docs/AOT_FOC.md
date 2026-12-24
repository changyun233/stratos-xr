# ARM64EC FEX 离线缓存验证

本流程使用 StratosXR 自编的 x64 `focprobe.exe`，验证 FEX 能否捕获已执行的来宾入口、生成 ARM64 代码缓存，并在新 Wine 进程中执行重定位后的缓存。宿主使用隔离的 ARM64 Wine 环境，设备使用 PICO 的 Android Bionic Proton。缓存覆盖率和耗时各自验收。这里的结果只适用于这些探针，不能外推至 MSFS 启动或飞行。

## 构建

从仓库根目录执行。若本机尚未准备 FEX 源码和交叉工具链，先运行 `scripts/build-arm64ec.sh`。FOC 构建使用准备好的 FEX-2610/Highball 基线，在新目录中同时生成 `FEXOfflineCompiler64.exe` 和 `libarm64ecfex.dll`。`JOBS` 缺省为 8。

```bash
JOBS=6 scripts/build-window-fex.sh aot-foc
scripts/build-foc-probe.sh
scripts/build-foc-probe.sh --wide
scripts/build-foc-probe.sh --large
scripts/build-foc-wine.sh
scripts/build-foc-clock.sh
```

记录前两种配套构建所打印的目录。以下命令中，`pair` 指含 `fexbuild/Bin/` 的 FEX 配对目录，`wine` 指 `build-foc-wine.sh` 的输出目录。Android 时钟为 NDK r27 交叉构建的 ARM64 API 28 程序，输出至 `build/foc-clock/foc-clock`。只有设备的 `--measure` 需要该程序。

```bash
pair=build/aot-foc-REPLACE
wine=build/foc-wine-REPLACE
python3 -B -m scripts.run_foc_host "$pair" "$wine" build/foc-check-host
python3 -B -m scripts.run_foc_host "$pair" "$wine" build/foc-check-host-wide --wide
python3 -B -m scripts.run_foc_host "$pair" "$wine" build/foc-check-host-large --large
bash tests/test-foc-clock.sh
python3 -B -m unittest discover -s tests -p 'test_foc_cache.py'
python3 -B -m unittest discover -s tests -p 'test_run_foc_device.py'
```

设备流程需要空闲且已唤醒的授权 B3110，以及指向该设备的 `ANDROID_SERIAL`。每次提供新的输出目录。普通样本验证功能，宽样本和大样本覆盖多个来宾与宿主代码页。设备计时可选择宽样本或大样本。宿主流程验收功能和回退。

```bash
: "${ANDROID_SERIAL:?Set the authorized headset serial}"
python3 -B -m scripts.run_foc_device "$pair" build/foc-check-device
python3 -B -m scripts.run_foc_device "$pair" build/foc-check-device-wide --wide
python3 -B -m scripts.run_foc_device "$pair" build/foc-measure-device --wide --measure
python3 -B -m scripts.run_foc_device "$pair" build/foc-measure-device-large --large --measure
```

## 缓存生成与回放

1. 使用同一探针比较空缓存 JIT、普通 DiskCache 冷运行和暖运行。按来宾 RVA 核对执行覆盖，暖 DiskCache 必须全部安装并达到零 JIT，才能进入计时。
2. 开启 `FEX_ENABLECODECACHINGWIP`，关闭普通 DiskCache。新进程记录执行过的入口，Wine 正常退出时写出 CodeMap。随后执行 `FEXOfflineCompiler64.exe process-all --main-only focprobe.exe`。该命令只生成指定的纯 x64 主程序缓存，系统 DLL 可按需 JIT。
3. 对 FXCC v2 文件核对源码摘要、来宾块、代码页和重定位布局。新进程验证 `Loaded cache`、实际安装数量、来宾映像基址、校验值和零主程序 JIT。另开一轮 FEX 内部缓存验证。
4. 保持同一个产物，分别切换 MaxInst 和替换同名 PE。第二个 PE 与原文件有相同字节数、时间戳和 `SizeOfImage`，内容不同。两轮都应回退 JIT。另要求编译器拒绝用旧 CodeMap 生成已变化的 PE。换回原 PE 后复验命中和产物摘要。
5. 支持 `STRATOS_FEX_REPLAY_MAIN=1` 的配对会额外验证只读主程序回放和 FEX 内部缓存校验。该模式只查找主映像缓存。测试核对回放前后的 CodeMap 摘要，确认配置和映像不匹配时回退 JIT。宿主还在一次性目录中截断 FXCC 头部和页表，验证常规与只读主程序回放的拒收、完整 JIT 回退，以及还原后的缓存命中。

可区分的三个数量是 CodeMap 捕获入口、FXCC 实际安装块和执行时观察到的 JIT 或 DiskCache 入口。单次捕获的一个来宾入口可生成多个已安装块。这三个计数的用途不同，报告应分别保留。

| 探针布局 | 已执行的捕获入口 | FXCC 安装块 |
| --- | ---: | ---: |
| 初始宽样本 | 258 | 265 |
| 加入预热专属等待的宽样本 | 257 | 266 |
| 4,096 个目标的大样本（宿主） | 4,097 | 4,106 |

第二版在普通 DiskCache 预热进程中通过 `STRATOS_FOC_PRIME=1` 等待 500 ms，给低优先级异步写线程提交机会。编入该分支改变了探针的代码布局，因此两版入口和安装数应各自记录。旧设备实验的三次暖运行分别命中冷运行顺序最前的 45、87、116 项，并且各前缀没有空洞。该分布与写队列的尾部尚未提交一致。500 ms 等待位于计时之外，正式对照通过相同的来宾调用点执行 `Sleep(0)`。

大样本由同一份 C 源码生成，输出标签为 `FOCLARGE`，校验和为 `e273cbb185a828c1`。构建对两份 PE 分别核对 4,096 个唯一目标符号及地址。读取守护版配对 `jSV74JnI` 与宿主 Wine `6ZXsrVCo` 的完整验收中，普通 DiskCache 命中 4,097 个入口，常规 FXCC 及只读主程序模式均安装 4,106 块，三种回放均为零 JIT。FXCC 涉及 129 个来宾页和 856,064 字节宿主代码。截断文件触发只读主程序模式拒收，安装数为零、JIT 为 4,097，所有只读阶段的 CodeMap 摘要一致。Linux/QEMU 本地结果位于 [大样本报告](../build/foc-large-final-host.7oaKBPh9/report.json)。

### 部分覆盖的功能回归

`--partial` 使用独立生成的自编探针。在同一个 PE 和固定的代码生成配置下，只捕获半输入执行到的入口，再将生成后的 CodeMap 哨兵复原到本次临时目录。随后用只读主程序回放执行半输入与全输入：前者核对已编译部分，后者逐个比较新出现的 JIT RVA 和先前全输入基线中未覆盖的 RVA。两次都核对 FXCC 和 CodeMap 摘要。半输入只接受该探针的 `STRATOS_FOC_HALF=1`，普通 DiskCache 关闭。

```bash
scripts/build-foc-probe.sh --partial
python3 -B -m scripts.run_foc_host "$pair" "$wine" build/foc-partial-host --partial
python3 -B -m scripts.run_foc_device "$pair" build/foc-partial-device --partial
```

功能回归使用单独的试验目录。`--partial` 独立于 `--wide`、`--large` 和 `--measure`，用来验证同一来宾进程中的缓存安装与回退 JIT 可以共存。两种输入都校验自编探针的输出。涉及真实程序的缓存覆盖和回退成本需要独立运行验证。

最终配对的独立设备功能回归中，全输入 JIT 覆盖 258 个入口，半输入捕获 130 个入口并生成 138 个可安装块。主程序回放执行半输入时安装 138 块、零 JIT；执行同一 PE 的全输入时安装 138 块，另有 128 个 RVA 逐项命中预期的未覆盖差集。两次回放的非空 CodeMap 哨兵与 FXCC 摘要均一致。15 条温控观测均为 Awake、状态 0、频率上限稳定。原注册表摘要、Wine 关闭与目录清理均通过核验。[设备部分覆盖报告](../build/foc-final-partial.m9hqKbG5/partial/report.json)

## 项目补丁

- [Bionic 支持](../patches/fex/aot-bionic-fixes.patch) 将缓存文件按只读映射，再由 FEX 复制进自己的代码缓冲，适应 Android 私有数据目录。它也修正了 FOC 的 sibling EXE 调用路径。
- [FOC 配置与捕获](../patches/fex/aot-foc-config.patch) 在日志前初始化配置，为生成子进程读取来宾配置和环境，加入主机特征、代码生成配置与源码配对标识，并用 PE 内容强化映像 ID。探针诊断按需启用。
- [主程序生成模式](../patches/fex/aot-foc-main-only.patch) 为 `process-all` 提供明确的主程序选择，校验 x64 PE 并保留真实子进程失败状态。
- [重定位](../patches/fex/aot-foc-relocations.patch) 将各编译单元的重定位位置转换为最终宿主代码缓冲中的偏移。普通 DiskCache 仍按单元保存。旧产物的偏移可在单元边界回绕，并覆盖前一单元的代码。
- [完整性检查](../patches/fex/aot-foc-integrity.patch) 核对写出与读取的边界，并让不完整缓存回退 JIT。探针的 [只读 FXCC 检查](../scripts/foc_cache.py) 额外核对文件长度以及块、页和重定位表之间的关系。
- [只读主程序回放](../patches/fex/aot-foc-replay.patch) 提供可选的 main-only 加载路径，并保留已有 volatile metadata 的选择规则。

## 时钟与安全边界

设备时钟在 Wine 客户端 `fork` 前读取 `CLOCK_MONOTONIC`，在 `wait4` 返回后再次读取。报告记录整个客户端生命周期、来宾退出状态及 `wait4` 提供的用户态和内核态 CPU 时间。持久 wineserver 是独立进程，其 CPU 时间在这个客户端统计边界之外。ADB 传输、温控检查、服务身份确认、日志读取和离线生成均在计时区间之外。原生时钟使用干净的加载环境，子 Wine 再恢复包含 Android shim 的启动环境。计时主进程关闭 FEX 诊断输出并验证自编 PE 的结果。

新时钟还从同一次 `wait4` 返回中读取峰值 RSS（Linux KiB）、minor fault 和 major fault 计数。字段逐次保存在 `status.json`，汇总要求整批 52 条记录完整，再计算各模式的峰值 RSS 中位数、最大值和 fault 中位数。原计时轮使用的时钟只提供 CPU 时间，因此这些旧报告仍可复算墙钟和 CPU。RSS 统计边界跟随被等待的客户端，评估共享程度或系统整体内存需要另测 PSS、SwapPss 和系统内存。

`thermal_ok` 仅验收每次观测的 Awake、系统温控状态 0，以及 CPU 5 和 CPU 6 的频率上限与首样本一致。实际工作频率和系统初始热状态需要单独观测。

计时先验证每种模式，再按均衡顺序重复。报告应附构建配对指纹和各产物摘要，区分普通 DiskCache、常规 FXCC 回放与可选的只读主程序回放。逐次模式、顺位、客户端用时和 CPU 时间保存在设备 `status.json`，主报告记录中位时长和配对比较。

### PICO 四路计时

使用配对 `jSV74JnI`（源码标识 `2c6dd45f29f37bd0d4f19c9070b9a88f4b797d74`）完成两次独立试验。正序先跑宽样本，再跑大样本。倒序先跑大样本，再跑宽样本。每个样本在每次试验中都完成 4 次无计分预热和 12 组四路交错对照，并获得 147 条温控观测。四组均为 Awake、温控状态 0，CPU 5 和 CPU 6 上限分别为 1,900,800 和 1,497,600 kHz。跨次试验的配对和探针 SHA-256 一致，四组均完成专属 Wine 服务关闭、临时目录清理和原注册表摘要核对。

墙钟列为中位数及 Q1–Q3，单位为 ms。CPU 列先求每次客户端的用户态与内核态用时之和，再取中位数。

| 样本与模式 | 正序墙钟 ms | 倒序墙钟 ms | 正序 CPU ms | 倒序 CPU ms |
| --- | ---: | ---: | ---: | ---: |
| 宽样本（257 个入口） · JIT | 77.633 [74.908, 79.647] | 78.876 [76.947, 80.383] | 64.850 | 65.472 |
| 宽样本（257 个入口） · 暖 DiskCache | 73.488 [71.112, 74.604] | 71.498 [68.931, 72.820] | 60.434 | 59.718 |
| 宽样本（257 个入口） · 常规 FXCC | 76.287 [73.028, 77.163] | 75.306 [72.572, 77.774] | 62.245 | 62.619 |
| 宽样本（257 个入口） · 只读主程序 FXCC | 70.405 [68.078, 73.521] | 71.282 [68.568, 72.393] | 58.368 | 56.781 |
| 大样本（4,097 个入口） · JIT | 202.124 [197.124, 203.250] | 206.348 [205.101, 213.609] | 181.892 | 184.950 |
| 大样本（4,097 个入口） · 暖 DiskCache | 89.627 [88.028, 92.056] | 92.443 [89.565, 95.038] | 76.150 | 77.902 |
| 大样本（4,097 个入口） · 常规 FXCC | 80.525 [80.025, 81.429] | 82.360 [79.003, 87.304] | 66.910 | 67.422 |
| 大样本（4,097 个入口） · 只读主程序 FXCC | 78.401 [74.701, 80.252] | 76.898 [75.518, 78.550] | 64.839 | 63.720 |

每组以同一轮的基线用时减候选用时。合并列按每种负载的原始 24 个差值复算，四分位使用包含样本两端的定义。正值和胜场表示候选路径较快。

| 样本 | 候选 / 基线 | 正序中位差 ms / 胜场 | 倒序中位差 ms / 胜场 | 合并中位差 ms [Q1, Q3] | 合并胜场 |
| --- | --- | ---: | ---: | ---: | ---: |
| 宽样本（257 个入口） | 只读主程序 FXCC / 暖 DiskCache | 2.787 / 9/12 | −0.127 / 5/12 | 1.533 [−2.085, 4.410] | 14/24 |
| 宽样本（257 个入口） | 常规 FXCC / 暖 DiskCache | −3.132 / 4/12 | −6.333 / 1/12 | −4.736 [−7.811, −1.502] | 5/24 |
| 宽样本（257 个入口） | 只读主程序 FXCC / 常规 FXCC | 3.656 / 10/12 | 4.991 / 10/12 | 4.294 [1.264, 8.916] | 20/24 |
| 宽样本（257 个入口） | 只读主程序 FXCC / JIT | 7.144 / 10/12 | 7.384 / 12/12 | 7.384 [2.387, 10.321] | 22/24 |
| 大样本（4,097 个入口） | 只读主程序 FXCC / 暖 DiskCache | 11.723 / 12/12 | 15.633 / 12/12 | 13.028 [10.832, 16.282] | 24/24 |
| 大样本（4,097 个入口） | 常规 FXCC / 暖 DiskCache | 8.361 / 12/12 | 9.332 / 10/12 | 8.361 [4.918, 11.796] | 22/24 |
| 大样本（4,097 个入口） | 只读主程序 FXCC / 常规 FXCC | 4.778 / 8/12 | 5.592 / 10/12 | 5.578 [1.523, 8.150] | 18/24 |
| 大样本（4,097 个入口） | 只读主程序 FXCC / JIT | 124.326 / 12/12 | 129.670 / 12/12 | 127.317 [124.114, 129.986] | 24/24 |

宽样本中，只读主程序相对暖 DiskCache 的配对中位差随顺序换号，合并四分位跨零，普通 FXCC 相对暖 DiskCache 的合并差值偏向 DiskCache。大样本中，只读主程序相对暖 DiskCache 和 JIT 各赢 24 组，相对常规 FXCC 赢 18 组，三个比较的合并四分位均为正。宽、大样本在计时前后分别核对暖 DiskCache 的 257、4,097 个入口和 FXCC 的 266、4,106 个安装块，三条暖回放路径均为零 JIT。只读主程序路径的 CodeMap 摘要一致。

路径对比采用同一负载的配对用时。计时对象是完整 Wine 客户端，覆盖进程启动、加载、缓存处理和执行。JIT 内核需要独立采样。普通 DiskCache 初始预热的 500 ms 等待位于计时区间之外，正式对照仍通过相同的来宾调用点执行 `Sleep(0)`。测量适用于这台 B3110 的这两个自编样本，其他设备或程序需要重新验收。

用下列只读入口复算两次试验。报告、退出清理、原注册表、温控和 CPU 顺位均通过校验才会输出统计。提前结束的试验可从各自输出目录查看诊断。

```bash
for run in build/foc-final-device.UX13ewaA build/foc-final-reverse.2epTUrEq; do
    python3 -B -m scripts.foc_timing "$run/wide"
    python3 -B -m scripts.foc_timing "$run/large"
done
python3 -B -m scripts.foc_timing build/foc-final-device.UX13ewaA/wide --merge build/foc-final-reverse.2epTUrEq/wide
python3 -B -m scripts.foc_timing build/foc-final-device.UX13ewaA/large --merge build/foc-final-reverse.2epTUrEq/large
```

### 宿主客户端内存诊断

这一轮是在 Linux/QEMU 隔离宿主上对 CLI 客户端行为做的额外观测。使用 FEX 配对 `jSV74JnI`、`scripts/build-foc-wine.sh` 生成的 ARM64 Wine `6ZXsrVCo`，以及 `scripts/build-foc-probe.sh --large` 生成的 4,097 入口探针。先在独立前缀完成完整功能验收和普通 DiskCache 预热，再轮换四条安静路径，每条测三次。等待器与设备时钟共用 `tools/android/foc_clock.c`，这里以宿主 C 编译器构建，其资源来自 Linux `wait4`。

| 路径 | 峰值 RSS 中位 KiB | 峰值 RSS 范围 KiB | Minor faults 中位 | Major faults 中位 |
| --- | ---: | ---: | ---: | ---: |
| JIT | 61,060 | 60,884–62,380 | 11,742 | 0 |
| 暖 DiskCache | 56,084 | 55,664–57,012 | 4,709 | 0 |
| 常规 FXCC | 54,472 | 54,452–55,892 | 4,032 | 0 |
| 只读主程序 FXCC | 54,352 | 53,824–54,704 | 4,029 | 0 |

三组里，两条 FXCC 路径的客户端峰值 RSS 都低于对应的暖 DiskCache。本样本观测到的客户端高水位差处在数 MiB，远小于 WIP 与普通路径初始共享代码缓冲的 112 MiB 分配差。该 RSS 口径含 QEMU 客户端开销，持久 wineserver 单独运行。峰值 RSS 衡量进程驻留高水位，PSS 另按共享比例分摊。Minor 和 major 是缺页分类，实际磁盘 I/O 量需要独立的 I/O 计数。设备 Bionic Wine、页映射和工作集需要各自实测。

宿主功能复测沿用上文 `run_foc_host --large`，同源等待器以 `bash tests/test-foc-clock.sh` 检查。诊断轮的逐次数据及运行顺序保存在本机忽略的 [memory.json](../build/foc-memory-host.J9mQ28Hq/memory.json)，对应 [功能报告](../build/foc-memory-host.J9mQ28Hq/report.json)。本轮临时驱动与前缀均位于该独立构建目录。

### 设备内存诊断状态

独立设备内存轮在大样本的三个无计分预热客户端后触发热状态 1，执行器在下一次启动前停止。宽样本内存轮未开始。后续短待机约 357 ms 后设备自行唤醒，四次空闲检查仍为热状态 1。试验 Wine 服务、私有目录和原注册表摘要通过结束核验。本轮不计分。原两档四路墙钟和 CPU 结果采用此前正反顺序的完整验收数据。[设备中止状态](../build/foc-memory.eAi55G8m/large/status.json)

随后在同一设备完成独立的内存诊断轮。两档分别剔除四个预热客户端，纳入每条路径 12 次。每档 147 个热样本均为 0，CPU 5/6 上限保持 1,900,800/1,497,600 kHz。Wine 停止、试验目录清理与原注册表摘要均通过验收。

| 样本 | 路径 | 峰值 RSS 中位 KiB | 最大峰值 RSS KiB | Minor faults 中位 | Major faults 中位 |
| --- | --- | ---: | ---: | ---: | ---: |
| 257 | JIT | 22,252 | 22,384 | 6,347 | 1 |
| 257 | 暖 DiskCache | 22,358 | 22,736 | 6,028.5 | 1 |
| 257 | 常规 FXCC | 22,446 | 22,604 | 5,969.5 | 1 |
| 257 | 只读主程序 FXCC | 22,300 | 22,548 | 5,960.5 | 1 |
| 4,097 | JIT | 24,336 | 24,792 | 14,314.5 | 1 |
| 4,097 | 暖 DiskCache | 27,310 | 27,540 | 7,592.5 | 1 |
| 4,097 | 常规 FXCC | 25,668 | 25,768 | 6,621.5 | 1 |
| 4,097 | 只读主程序 FXCC | 25,546 | 25,912 | 6,618 | 1 |

同轮配对下，只读主程序 FXCC 相对暖 DiskCache 的峰值 RSS 中位差在两档分别为 −68、−1,826 KiB，minor faults 中位差分别为 −67.5、−973.5。相对 JIT 的大样本峰值 RSS 中位差为 +1,102 KiB，minor faults 为 −7,695.5。大样本常规和只读 FXCC 客户端的峰值 RSS 都在约 25 MiB。这两个探针的进程驻留高水位没有出现 112 MiB 量级的变化。RSS 包含共享页的驻留部分，PSS 才按共享比例分摊。这里的 `wait4` 只记录该 Wine 客户端，持久 wineserver 及其他进程需另外计量。Minor 和 major 是缺页分类，实际磁盘 I/O 需另测。本轮只用于内存诊断，未并入此前两轮用时，也不外推至游戏工作集。

```bash
python3 -B -m scripts.foc_timing build/foc-memory.F95e4Kc2/wide
python3 -B -m scripts.foc_timing build/foc-memory.F95e4Kc2/large
```

设备执行器使用 `run-as` 在 xuser-4 下新建私有试验目录，准备独立 HOME、Wine 前缀、c: 映射、缓存和配置路径。system32 的 Wine 组件按固定允许名单从设备 Proton 包读入。Wine 继续使用 `map_merge_shim`，保持严格 TSO 选项，避免启用 Steam 客户端。只在核验本次服务身份和试验目录归属后，才停止本次 wineserver 和清理试验目录。保存原注册表前后摘要。执行失败或时钟异常时，检查 `status.json`、`thermal.json` 和可用的 `transport-failure.log`。若正确性已完成而计时失败，`report.json` 保留正确性数据。

仅使用仓库生成的两版 PE。设备原前缀、游戏、账号资料和已有缓存均不参与试验。宿主不完整缓存测试也只在一次性目录中运行。

## 与真实游戏启动的差距

历史 1080p 窗口轮 hw19 使用热 FOZ。进程年龄 15.45–15.58 秒时，4,080 次磁盘查询均命中并完成安装。到 101.84–102.05 秒，跨线程累计 91,417 次查询、91,414 次成功安装，另有 43,584 次跳过查询。第四组挂载期间仍有大量跳过和 JIT。独立的 hw43 在约第 22 和第 42 秒同样记录 4,080 次命中，两份快照完全一致，进程随后以 `0xc0000005` 退出，未观察到挂载完成或呈现。这些普通 DiskCache 计数只说明各轮已观测到的复用，无法量化 Direct 启动或 FXCC 收益。[hw19 窗口计数](../perfetto_analysis_report.md#hw19-成功取得热缓存及挂载计数) · [hw43 窗口计数](../perfetto_analysis_report.md#hw43-与-hw44-进程级-fex-诊断)

同构建 Steam Win32 27379955 在 B3110 的 Direct 完整菜单基线为 349.33–351.87 秒。统计轮在第 353.27 秒的跨线程 `CompileBlock` 累计为 59.15 秒，普通 DiskCache 查询计时累计约 17.10 毫秒，命中 0。151,066 次进入查询函数中可能有提前返回，另有 100,243 次执行断点守卫跳过和 0 次数据观察点跳过。编译计时包含查找、等待与实际编译，各线程可重叠，现有汇总也无法拆出主 EXE 与 DLL 各自的可回放比例。挂载后游戏 SwapPss 从约 792 MiB 增至 4,608 MiB，系统内存压力与线程等待可能重叠。启动关键路径仍需用阶段端点、线程依赖和内存观测来验证。[Direct 时间、压力和样本复算](BOOT_100S_DESIGN.md#哪些证据改变了排序) · [计数定义](FEX_PROFILE_CAUSES.md)

继续评估时，在同构建、完整内容、严格 TSO 和普通 FOZ 关闭的条件下，配对比较主 EXE-only FXCC 回放与 JIT 基线。按交换链、VFS 第三与第四组、世界加载、Start 和可交互主菜单记录墙钟，按主 EXE、DLL 和未知归属汇总可缓存块、实际接受块、回退 JIT 及其完结计时。同时记录主线程与关联工作线程的运行和等待、缓存读取与映射用时、PSS、SwapPss 和系统 MemAvailable。用完整启动成功率及可交互主菜单时间判断是否继续扩大覆盖。[启动验收和对照](BOOT_100S_DESIGN.md#立项顺序与验收) · [Direct 启动阶段](BOOT_STAGES.md)
