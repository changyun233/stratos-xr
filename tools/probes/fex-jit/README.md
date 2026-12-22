# FEXCore 合并构建的首触与热执行对照

`build/fex-jit/fex-jit-x86_64.exe` 是独立控制台 PE。它包含 1024 个编译时生成的私有 `noinline` 函数，分为四组，`.text` 为 829222 字节。每个函数用 8 个固定输入依次执行 8 条外层算术分支。每条分支由确定的输入和常量执行普通无符号整数加减、乘除、移位和按位运算。普通条件的另一侧可能未执行。四组函数和分发表都在编译时固定。PE 唯一的导入库是 Kernel32，调用普通计时、输出和退出 API。

- PE SHA-256 `6fc96c8547afd259289c9ad05bbd4bf238546dec378e8fc88a395c1a01c98a3d`
- `build/fex-jit/pe.txt` 含 `IMAGE_FILE_MACHINE_AMD64`、段尺寸及导入清单。Linux 本机构建保留 1024 个独立叶函数符号。PE 的 1028 个 `DIR64` 分发表重定位对应 1024 个叶函数和外部的四组表指针。
- 纯 Python oracle 用 `divmod` 和精确整数取模重新计算每批两个总和。它与生成 C 共用固定参数序列，算术实现独立。三次独立 Linux 进程每次均有 344064 次已校验调用，固定 hot 批的总和为 `107016100039040` 和 `440913371649498280`。宿主中位的首次、第二遍和热批分别约为 39.21、19.40、19.93 ns/调用。这些值来自宿主自检，不用于计算 FEX 加速。

## 构建和校验

```bash
bash scripts/build-fex-jit-probe.sh
build/fex-jit/fex-jit-native > build/fex-jit/native-1.csv
python3 -B tools/probes/fex-jit/report.py --cache-state native \
  --group native build/fex-jit/native-1.csv
python3 -B -m unittest discover -s tests -p test_fex_jit_probe.py
```

生成产物默认位于 `build/fex-jit/`，也可用 `FEX_JIT_PROBE_OUT` 指定独立目录。Windows 用本地 LLVM-MinGW 编译与静态链接，宿主用 `cc` 或环境变量 `FEX_PROBE_HOST_CC` 指定的 C 编译器。双方固定 `-O2 -fno-lto`。只编译宿主版本可传 `--host-only`。测试覆盖真实 Linux 输出与独立 oracle、错误校验和、次序和时钟不一致、截断、重复或额外样本，以及配对块结果。以上验证基于宿主测试和 PE 检查。

## 采集和读数

每次用新的进程运行同一个 PE，并以 stdout 保存独立 CSV。示例中的普通 Wine 命令由操作者在已经选定对应 FEX 构建的测试前缀中执行。保持 Wine、FEX 配置、设备、热/供电状态和缓存策略一致。两组均采用相同的保留策略，或者均在独立试验环境禁用跨进程转译缓存。采样顺序宜交替，例如通用、合并、合并、通用。每组至少 5 个独立进程可以观察进程间波动。

```bash
wine fex-jit-x86_64.exe > generic-01.csv
python3 -B tools/probes/fex-jit/report.py --cache-state same-retained-policy \
  --group generic generic-*.csv --group merged merged-*.csv
```

`--cache-state` 记录操作者声明。各轮固定 344064 次调用且正常退出才输出完整报告。输出写在测量结束之后。报告先核对每个批次的序号、调用数和两项整数结果，再汇总每个进程的指标并报告组内最小值、中位数、最大值。开关两组的比率为候选中位除以通用中位。每个进程内的五个热批先求中位，只产生一个进程样本。

需要控制执行顺序时，按实际顺序记录每个完整 ABBA 或 BAAB 块。A 代表通用构建，B 代表合并候选，每个 CSV 仍需来自一次独立进程。

```bash
python3 -B tools/probes/fex-jit/report.py --cache-state same-retained-policy \
  --block ABBA a01.csv b01.csv b02.csv a02.csv \
  --block BAAB b03.csv a03.csv a04.csv b04.csv
```

`block_ratio_distribution` 先对块内两次 A 和两次 B 分别求均值，再计算 B/A，最后报告各完整块的最小值、中位数和最大值。块内时距相近时，交替顺序有助于抵消线性时间漂移。CSV 不记录绝对时间或 DLL 身份，文件排列和运行条件由操作者核对。`groups` 仍保留每进程和未配对的分布。

| 阶段 | 执行范围 | 可比较的量 |
|---|---|---|
| `clock` | 128 次相邻计时读数 | QPC 计时基准，供判断短窗量级 |
| `first` | 每组第一次触碰其 256 个叶函数 | 首次执行总墙钟，含尚未执行的调度路径、翻译、代码页等成本 |
| `warm` | 同组立即重复相同路径 | 相同调用顺序与输入的第二遍墙钟 |
| `hot` | 5 批，每批 8 遍全部函数 | 进程内热执行 ns/调用 |

`first_minus_warm` 只表示同进程的首遍额外墙钟，未与页错误、CPU 调度、指令缓存或间接分支预测分离。即使没有跨进程缓存，首次入组仍可能复用通用调用和计时代码。PE 输出和宿主 oracle 可确定函数结果与负载相同。对 FEXCore 57 个模块合并是否改善翻译或热执行，仍需两套 FEX 的匹配 PE 数据。这个探针针对普通整数代码，无法外推到游戏启动、CPU/GPU 同步或其他指令工作负载。
