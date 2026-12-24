# x86-64 PE 静态翻译原型

原型从仓库自编的 [array_mix.S](../tools/aot/array_mix.S) 构建无依赖 x86-64 PE。翻译器读取该 PE 的入口、可执行 `.text` 和机器码，用 LLVM 反汇编验证每条指令的地址和字节，然后按支持的语义生成 C。编译器将该 C 优化为目标 ISA。差分测试从 PE 提取同一份机器码，在 Linux x86-64 以 Windows x64 调用约定直接执行，与 QEMU 用户态运行的 Linux AArch64 ELF 比较。

样例使用 64 位读取、乘法、异或和条件循环。1,024 组输入包含零长度、不同对齐与长度、全 1 输入及确定性伪随机数据。原始 x86 与 QEMU AArch64 的 1,024 行输出完全一致，SHA-256 为 `5283e5593829a820a46cc446f07090b897bdb1600848a0b16c05f9c787583159`。反汇编确认 Android ELF 的 `lifted_leaf` 运行原生 AArch64 指令，包括 `ldp`、`mul`、`eor` 与条件跳转。

## 构建和验证

Linux x86-64 主机需要 Clang、lld-link、llvm-objdump、aarch64-linux-gnu-gcc 和 qemu-aarch64。Android 与 Windows 产物分别由可选的 NDK 和 LLVM-MinGW 本地工具链构建。

```bash
ANDROID_NDK_ROOT="$PWD/build/android-sdk/ndk/27.0.12077973" \
LLVM_MINGW_ROOT="$PWD/build/fibers/toolchain" \
  bash scripts/build-aot-pe-leaf.sh
python3 -B -m unittest discover -s tests -p 'test_aot_pe_leaf.py'
```

产物都在 `build/aot-pe/`。在 Android API 28 或更新的 AArch64 测试环境直接运行 `check-android-arm64`，无参数。应返回 0 且输出与本地 `x86.txt` 一致。该 ELF 使用 Android 系统链接器。

LLVM-MinGW 已生成 `check-arm64ec.exe` 和 `aot-leaf-arm64ec.dll`。LLVM readobj 检查了 DLL 的 ARM64EC machine、CHPE 元数据与 `aot_leaf` 导出。独立的 AMD64 Windows 调用端从 x86 原始机器码的结果嵌入 1,024 个参考值。在支持 ARM64EC 的 Windows 或 Wine 测试环境，从同一隔离目录运行以下命令，替换 DLL 的完整 Windows 路径。

```text
check-mixed-x64.exe "C:\path\aot-leaf-arm64ec.dll"
```

成功返回 0 且输出 `Matched 1024 x86-64 reference cases through ARM64EC DLL`。1 表示结果不一致，2 表示用法或加载失败。宿主机已验证 Windows 产物结构，真机结果见下文。

## Windows 混合执行计时

先构建上一节的 ARM64EC DLL，然后在同一 LLVM-MinGW 路径下执行以下命令。

```bash
LLVM_MINGW_ROOT="$PWD/build/fibers/toolchain" bash scripts/build-aot-pe-bench.sh
```

AMD64 计时程序调用两份 DLL 的 `aot_leaf`。x64 DLL 从同一 `array_mix.S` 链接。ARM64EC DLL 使用从 PE 机器码生成的代码。

```text
bench-mixed-x64.exe "C:\path\aot-leaf-x64.dll" "C:\path\aot-leaf-arm64ec.dll"
```

当前版本执行[22 档长度扫描和混合分流实验](AOT_SWEEP.md)。下文最初的双点版本对 8 和 1024 项的数组分别执行一轮热身和九轮 QPC 计时，每轮分别发起 200,000 和 8,000 次调用，并交替先跑 x64 或 ARM64EC。每轮比较两种路径的校验和，且打印每次调用平均纳秒和最终中位差（ARM64EC 减 x64）。该差包含来宾执行、原生循环优化与跨架构派发等成本，无法直接分离其中的派发开销。基准只覆盖这一叶函数与所选输入规模。

静态原型要求单一 `.text` 从入口开始，只接受样例用到的寄存器、内存形式和指令。分支必须落在已解码的指令边界上，读入的寄存器和零标志必须在每条到达路径上已定义。当前支持同进程可读地址和小端 64 位整数语义；生产集成还需要处理任意 ABI、间接控制流、栈、异常、浮点、跨线程内存排序及映像加载等问题。

## PICO B3110 混合执行实测

2026-12-24，游戏与 Wine 空闲后，先在 Android 上运行原生 AArch64 ELF。与原始 x64 机器码的 1,024 行输出逐字节相同。随后在隔离的 xuser-4 前缀中，x64 调用程序经 Proton 11 / FEX 调用 ARM64EC DLL，全部 1,024 个参考用例一致。保留严格 TSO，关闭 FEX 磁盘缓存。输出记录在本机 `build/aot-pe/android-live.txt` 和 `mixed-device.txt`。

下表为每次独立进程内 9 轮的中位数，单位纳秒/调用。所有轮次校验和均匹配。

| 数组元素数 | 实现 | 第 1 次 | 第 2 次 | 第 3 次 | 三次中位数 |
|---:|---|---:|---:|---:|---:|
| 8 | x64 DLL 经 FEX | 20.94 | 17.98 | 19.06 | 19.06 |
| 8 | ARM64EC DLL | 102.11 | 91.58 | 100.37 | 100.37 |
| 1024 | x64 DLL 经 FEX | 1785.44 | 1643.65 | 1730.85 | 1730.85 |
| 1024 | ARM64EC DLL | 816.74 | 790.76 | 822.41 | 816.74 |

8 项时，ARM64EC 路径耗时约为 x64 的 5.27 倍。1024 项时，ARM64EC 吞吐约为 x64 的 2.12 倍。没有测定两条路径的交叉点。推荐优先验证有明确接口、单次能完成整批计算的算子，避免在内层循环逐元素跨架构调用。该测量只涉及自编整数循环，未翻译 MSFS 主程序，未测得游戏启动或飞行提速。

混合测试包装脚本在程序全部输出后返回 1。其末尾先检查 Wine 空闲再比较三个注册表文件的测试前后摘要，未逐项保存状态。事后确认 Wine 已退出，测试临时目录已清理。无法确认注册表文件字节完全未变。
