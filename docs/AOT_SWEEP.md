# B3110 批量调用与混合执行实测

2026-12-24。实验使用隔离 xuser-4、Proton 11、FEX 严格 TSO、关闭磁盘缓存。没有安装 APK 或启动 MSFS。所有样例均为自编程序或从 Wine 开源组件构建的库。设备测试程序和 ADB 均返回 0，Wine 空闲、临时目录清理成功。每组前后 system.reg、user.reg 摘要有变化，userdef.reg 不变。未检查注册表内容，无法确认具体变更。原始日志和摘要仅保存在本机 `build/aot-sweep/`。

## 如何选择批大小

[整数循环](AOT_PE_LEAF.md)与 [ASCII 折叠求和](AOT_PE_BYTE.md) 分别通过 1,024 组 x64 参考结果的差分验证，包含原生 Android ARM64 和 x64 调用 ARM64EC DLL 两条路径。x64 基准通过函数指针调用同一导出，固定输入起点，比较 FEX 翻译的 x64 汇编与从原 PE 生成的 C 经 LLVM 编译后的 ARM64EC。两条路径还包含了编译优化差异。

每次扫描测 22 种长度，0 至 4,096。首轮升序、第二轮降序、第三轮交错。每个长度热身一轮，再计时 8 轮，交替先后顺序并校验结果。下表的倍率为各次扫描中两种实现的中位耗时之比 x64/ARM64EC，再取三次中位数。大于 1 表示 ARM64EC 更快。

| 长度 | 64 位整数，单位为元素 | ASCII，单位为字节 |
|---:|---:|---:|
| 8 | 0.209× | 0.190× |
| 80 | 0.997× | 0.734× |
| 96 | 1.127× | 0.840× |
| 112 | 1.239× | 0.952× |
| 128 | 1.281× | 0.974× |
| 160 | 1.424× | 1.023× |
| 192 | 1.447× | 1.233× |
| 1,024 | 2.101× | 1.663× |
| 4,096 | 2.226× | 3.133× |

实验分流规则选取每次扫描均至少 1.10×、每次至少 6/8 轮 ARM64EC 更快、所有更大的已测长度亦满足要求的最小非零测试点。由此得到整数 112 项（896 字节）与 ASCII 192 字节。它们限于所测硬件、实现和数据，未确定精确交叉点。

## 用新的长短混合输入验证

每次准备 4,096 个请求。短请求长度 1–64，长请求长度 257–1,024，按目标比例伪随机选择。两档避开临界区，故此处只检验分流方向，不验证临界点精度。三次分别改变伪随机种子和比例测试顺序。每种比例逐请求核对输出，再热身并轮换计时 9 轮。混合版本每次调用都判断长度，计入判断开销。以下分别取三次进程内中位数的中位数，单位纳秒/调用。节省比例相对同一行两种固定路径中的较快者，负数表示耗时增加。

| 算子 | 目标短请求比例 | x64 | ARM64EC | 按长度分流 | 分流节省 |
|---|---:|---:|---:|---:|---:|
| 整数 | 95% | 114.19 | 142.08 | 88.44 | 22.55% |
| 整数 | 75% | 316.24 | 228.52 | 193.46 | 15.34% |
| 整数 | 50% | 544.50 | 333.62 | 316.07 | 5.26% |
| 整数 | 10% | 947.43 | 498.43 | 498.27 | 0.03% |
| ASCII | 95% | 323.07 | 166.83 | 209.02 | −25.29% |
| ASCII | 75% | 957.90 | 296.21 | 322.08 | −8.73% |
| ASCII | 50% | 1,588.27 | 433.78 | 447.04 | −3.06% |
| ASCII | 10% | 2,968.96 | 713.68 | 730.07 | −2.30% |

额外对照保留 ASCII 请求长度序列。固定数据起点后，95% 短请求时分流节省 22.42%。保留随机起点并将每个字节最高位置 1，让所有输入绕过大写转换，分流节省 12.54%。原始 x64 有条件跳转，ARM64EC 产物在分类处使用 CSEL。两次对照还改变了数据重用或字符分布，缺乏分支失误计数，无法单独归因。没有配平频率和温度。保留整数请求分流作为候选，ASCII 不采用通用长度阈值。

## 开源 zlib 的同源对照

使用 [独立解压探针](../tools/aot/bench_inflate.c) 测修复默认分配器后的 Wine zlib 相同源码，分别编译普通 x64 和 ARM64EC DLL，均无系统安装或游戏覆盖。此项是从源码原生编译。每轮先核对默认分配器的两段式 inflate 和输出，再对同一压缩块用 uncompress 重复解压，计入初始化、分配和释放，排除压缩时间。下表为三次进程内 8 轮中位数的中位数，单位纳秒/块。

| 解压后大小 | 输入内容 | 压缩后字节 | x64 | ARM64EC | 两列比值 |
|---:|---|---:|---:|---:|---:|
| 64 B | 重复文本 | 50 | 1813.99 | 955.07 | 1.90× |
| 64 B | 伪随机 | 75 | 831.72 | 503.75 | 1.65× |
| 4 KiB | 重复文本 | 77 | 11133.01 | 9439.06 | 1.18× |
| 4 KiB | 伪随机 | 4107 | 3653.32 | 3395.12 | 1.08× |
| 64 KiB | 重复文本 | 254 | 97721.88 | 96112.50 | 1.02× |
| 64 KiB | 伪随机 | 65562 | 49031.25 | 47296.88 | 1.04× |

64 KiB 重复文本三次分别为 0.99、1.06、1.01 倍，未见稳定的大块提速。游戏实际调用量与分布未知。后续按[公开组件候选](AOT_CANDIDATES.md)验证映射与使用情况，保留默认路径。

## 复测

在 Linux 主机核对设备并设置 ANDROID_SERIAL，确认游戏、Steam 与 Wine 都已退出。以下目录必须是新的输出目录。运行脚本会启动隔离前缀的 Wine，可能刷新注册表。不要将日志和注册表摘要入库。

```bash
export LLVM_MINGW_ROOT="$PWD/build/fibers/toolchain"
export ANDROID_NDK_ROOT="$PWD/build/android-sdk/ndk/27.0.12077973"
bash scripts/build-aot-pe-leaf.sh array
bash scripts/build-aot-pe-leaf.sh byte
bash scripts/build-aot-pe-bench.sh
bash scripts/build-aot-inflate.sh
out=$(mktemp -d build/aot-run.XXXXXXXX)
for kind in array byte; do
    src=build/aot-pe
    if [ "$kind" = byte ]; then src=build/aot-byte; fi
    cp build/aot-sweep/bench-policy-"$kind".exe "$src/"
    if [ "$kind" = byte ]; then cp build/aot-pe/bench-mixed-x64.exe "$src/"; fi
    python3 -B scripts/run_aot_device.py "$src" "$out/$kind-mix"
    python3 -B scripts/run_aot_device.py "$src" "$out/$kind-policy" --bench-pe "bench-policy-$kind.exe"
    python3 -B scripts/aot_sweep.py "$out/$kind-mix" --policy "$out/$kind-policy"
done
for control in FIXED_START NO_UPPERCASE; do
    cp build/aot-sweep/bench-policy-"$control".exe build/aot-byte/
    python3 -B scripts/run_aot_device.py build/aot-byte "$out/$control" --bench-pe "bench-policy-$control.exe"
    python3 -B scripts/aot_sweep.py "$out/byte-mix" --policy "$out/$control"
done
python3 -B scripts/run_aot_device.py build/aot-inflate "$out/inflate" \
    --check-pe check-inflate.exe --bench-pe bench-inflate.exe \
    --x64-dll probe-x86_64.dll --ec-dll probe-arm64ec.dll
```

阈值写在构建脚本中。若新扫描选出的阈值不同，分析器会拒绝按新阈值解读旧策略，需重新构建策略并单独验证。

## 将多次调用合成一次 ARM64EC 调用

[批量探针](../tools/aot/bench_batch.c)使用两种自编算子。每个算子各跑四组长短混合请求，每组 4,093 项。逐条 x64、逐条 ARM64EC 和 ARM64EC 每次处理 1、4、16、64 项的六条路径均写出全部中间结果。上一项结果作为下一项 seed，跨批次保留依赖。每批 64 项时跨架构调用由 4,093 次降到 64 次，最后一批 61 项。每批 1 项用于观察额外描述符开销。请求表预先准备，耗时不含上游收集、排队或打包。DLL 仅接收测试程序构造的有效范围。

在 x86-64 主机上以原始 Windows 调用约定的汇编为参考，逐项检查翻译后版本，启用 ASan/UBSan。静态 AArch64 版本在 QEMU 下执行，全部输出与主机逐字节比较。2026-12-24 两个算子共 32,744 个链式结果通过。ARM64EC DLL 已检查两个导出和 CHPE 元数据。设备降温后，两组真机测试均已完成。离线缓存路线另见 [FEX 离线探针](AOT_FOC.md)。

```bash
LLVM_MINGW_ROOT="$PWD/build/fibers/toolchain" bash scripts/build-aot-batch.sh
# 设备已核验且设置 ANDROID_SERIAL 后进入真机阶段。每轮使用新目录。
out=$(mktemp -d build/aot-batch/run.XXXXXXXX)
for type in array byte; do
    python3 -B scripts/run_aot_device.py "build/aot-batch/$type" "$out/$type" || break
done
```

仅分析 status.json 中 thermal_ok、wine_idle、cleanup 均为 true 且全部进程和 ADB 退出码为 0 的完整结果。bench-*.stdout 中 mode 0、1 表示逐条 x64、逐条 ARM64EC，mode 2 至 5 表示上述四档批量调用。每组预热一次，轮换次序计时六轮，ns 为每项耗时。此格式独立于长度扫描。

对每个算子的完整真机输出分别运行分析器。

```bash
python3 -B scripts/aot_batch.py "$out/array" > "$out/array.json"
python3 -B scripts/aot_batch.py "$out/byte" > "$out/byte.json"
```

分析器要求从初检到第三个进程退出的九条热采样全齐、热状态均为 0、CPU5 和 CPU6 频率上限与初检一致。它核对三次试验的输入组顺序、每轮的六种调用方式及各自批大小。输出先取每个进程六轮的每项耗时中位数，再汇总各进程中位数。加速倍数先按同一进程、同一混合组计算基线耗时除以当前方式耗时，再取三次的中位数。最快逐次基线在每个进程内取 x64 和 ARM64EC 逐次方式中的较快值。胜数统计当前方式严格快于所比较基线的进程数。相同耗时不计胜。

### B3110 计时内组装与预组装对照

2026-12-24，预组装和计时内组装分别运行三次独立进程，每次每组六轮。后者从分散的偏移、长度数组读取请求。逐次路径直接取字段调用，批量路径在计时区逐批填充栈上描述符，随即调用同一个 ARM64EC 算子。两版都已知本次请求集合，未引入等待凑批的延迟。下表以各自进程中更快的逐次调用为基线。每格均在该组三个进程中全部胜出。

| 算子 | 短请求目标占比 | 预组装 16 项 | 预组装 64 项 | 计时内组装 16 项 | 计时内组装 64 项 |
|---|---:|---:|---:|---:|---:|
| 整数 | 95% | 1.672× | 1.839× | 1.609× | 1.777× |
| 整数 | 75% | 1.477× | 1.452× | 1.490× | 1.564× |
| 整数 | 50% | 1.280× | 1.303× | 1.262× | 1.264× |
| 整数 | 10% | 1.218× | 1.164× | 1.228× | 1.183× |
| ASCII | 95% | 1.675× | 1.784× | 1.700× | 1.810× |
| ASCII | 75% | 1.344× | 1.395× | 1.368× | 1.407× |
| ASCII | 50% | 1.228× | 1.239× | 1.191× | 1.259× |
| ASCII | 10% | 1.212× | 1.135× | 1.144× | 1.151× |

四份状态记录各含九次热采样，均为 0，组内 CPU5 与 CPU6 的频率上限保持不变。预组装试验的计算盒表面聚合值约 38.02–41.42 °C，计时内组装试验约 43.83–44.21 °C。不能用两列差值估算单独的打包开销。各轮正常关闭 Wine 并清理探针，隔离前缀的 `system.reg` 和 `user.reg` 文件摘要刷新，`userdef.reg` 保持不变。

下一步可在拥有完整请求列表的公开调用方先试每批 16 项。若现成请求以短任务为主，可另外测每批 64 项。两种算子的 95% 短请求组都在 64 项时更快。整数的 10% 组两次对照均在 16 项时更快。不要让同步调用方等待队列填满。该结论限于自编微基准，还需在启动关键路径找到真实调用方并测量等待和端到端耗时。

```bash
bash scripts/build-aot-batch.sh --pack-inputs
out=$(mktemp -d build/aot-batch-packed/run.XXXXXXXX)
for type in array byte; do
    python3 -B scripts/run_aot_device.py "build/aot-batch-packed/$type" "$out/$type" || break
    python3 -B scripts/aot_batch.py --packed "$out/$type" > "$out/$type.json" || break
done
```
