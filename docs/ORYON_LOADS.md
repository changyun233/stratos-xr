# Oryon 访存对照

[启动热点](BOOT_STAGE_HOTSPOTS.md)中的 `LOADMEMTSO` 表示 FEX IR 分类。当前归档只有代码代际和 IR 标签，没有数据地址、对齐情况或实际执行的 ARM 指令。不能根据该标签直接断言游戏发生了非对齐访问。

[自编探针](../tools/android/oryon_loads.c)针对固定版 FEX 的 [LoadMemTSO 发射器](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/FEXCore/Source/Interface/Core/JIT/MemoryOps.cpp)中几种可能的 64 位标量加载，另加普通 LDR 作为参照。每次加载 8 字节，相对 128 字节对齐基址的偏移分别为 0、1、12 和 60。其中 1 未自然对齐但未跨 16 字节边界，12 跨 16 字节边界，60 同时跨 64 字节边界。

## 复测

```bash
out=build/oryon-loads
mkdir -p "$out"
cc=build/android-sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang
"$cc" -std=c11 -O2 -Wall -Wextra -Werror -Wl,-z,max-page-size=16384 \
  tools/android/oryon_loads.c -o "$out/loads"
python3 -B -m unittest discover -s tests -p test_oryon_loads.py
```

在已核对序列号的空闲设备上，使用一次性本地目录存放 `loads`。用 `taskset 20 ./loads` 和 `taskset 40 ./loads` 分别在 CPU 5 和 CPU 6 运行，退出后清理临时文件。CPU 发生迁移时返回 3 并丢弃本轮。预检按字节复制计算参考值，错误结果返回 2。预检触发 SIGBUS 或 SIGILL 的组合跳过计时，分别标记故障和不支持。QEMU 只验证程序行为。

每轮对四个间隔 128 字节的热地址重复加载，循环体含 16 个加载操作。先预热，再交错测 9 次，每次 524,288 个加载，取每个操作的耗时中位数。包含分支与计时开销。调度、频率及温控均可能改变结果。该指标描述独立加载吞吐，不能代表单条依赖链的延迟、完整的 x86 内存顺序或 FEX 处理对齐异常后的代价。实验不改游戏代码或 TSO 配置。

## B3110 实测，2026-12-24

游戏和 Wine 退出后，在 CPU 5、6 各运行三次，结果为各次中位数的中位数，单位为纳秒/加载。原始文件保留在本机 `build/oryon-loads/cpu{5,6}-{1,2,3}.csv`。

| 指令 | CPU 5 偏移 0 / 1 | CPU 6 偏移 0 / 1 | 偏移 12 / 60 |
|---|---:|---:|---|
| LDR | 0.2796 / 0.2801 | 0.2574 / 0.2574 | 两核均正常 |
| LDAR | 0.2994 / 0.2632 | 0.2572 / 0.2574 | 两核均 SIGBUS |
| LDAPR | 0.2632 / 0.2822 | 0.2575 / 0.2573 | 两核均 SIGBUS |
| LDAPUR | 0.2750 / 0.2632 | 0.2573 / 0.2574 | 两核均 SIGBUS |

偏移 1 的非对齐读取没有一致的明显降速。偏移 12、60 的 64 位有序加载跨越 16 字节边界，在三个轮次均触发了预检信号。这只能确认硬件和系统对裸指令的行为。FEX 有自己的异常处理和指令修补路径，下一步应先统计真实应用进入该路径的次数及累计耗时，再判断是否值得优化。保留严格 TSO。
