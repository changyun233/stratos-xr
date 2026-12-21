# 整数栅格化基准

基准用固定种子生成 48 个整数三角形，在 48×48 的网格上逐个测试像素中心。每轮输出覆盖数 `12927`，以及坐标与三角形编号的加权和 `8092872`。Linux 测试用逐点叉积独立计算这两个值，C 程序在计时结束后验证每个批次的结果。

```sh
./scripts/build-geometry-probe.sh
./build/geometry-probe/geometry-native --batches 3 --passes 4
python3 tests/test-geometry-probe.py -v
```

构建目录含 `geometry-native`、`geometry-x86_64.exe` 和 `geometry-arm64ec.exe`。Windows 两个目标使用现有 LLVM-MinGW，也可用 `LLVM_MINGW` 指向工具链根目录。仅构建 Linux 参考程序时传 `--host-only`。三个基准目标使用 `-O2 -fno-lto`。当前 FEX 候选使用 Oryon `-mtune=oryon-1`。ARM64EC ThinLTO 构建在 LLD 链接带别名的符号时失败。比较通用构建和 Oryon 候选时，两端运行同一份 `geometry-x86_64.exe`，使用相同启动及缓存条件。

CSV 以 `first-call` 记录进程首次调用栅格化代码，调用次数为 1。默认随后在同一进程记录 5 个 `hot` 批次，每批 8 次调用。`--batches` 可取 1–8，`--passes` 可取 1–16。计时窗口包括整数栅格化与累加。输入生成、结果校验和 CSV 输出在计时窗口之外。

每次调用耗时为 `ticks / ticks_per_second / passes` 秒。Windows 读取 QPC，Linux 读取 `CLOCK_MONOTONIC`。跨进程保留的转译缓存会影响首次调用耗时，因此记录对照两端的缓存热度。

每次进程启动的原始输出各存为一个 CSV，再按编译选项汇总。下例将此次对照标为短测试。

```sh
python3 tools/probes/geometry-summary.py --short-test \
  --group generic generic-*.csv --group oryon oryon-*.csv
```

汇总先对每个进程内的热批次求每次调用耗时的中位数，再在每组选项中对这些进程值求中位数。首调用和热调用分别计算相对基线的耗时比，默认以首组为基线。交叉比较要求所有 CSV 的每进程批次和每批调用次数相同。
