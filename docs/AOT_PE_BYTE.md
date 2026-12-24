# ASCII 字节处理的 PE 静态翻译

[样例](../tools/aot/ascii_fold_sum.S) 保留 `aot_leaf(data, length, seed)` 的三参 ABI。这里 `length` 是字节数。函数读取无符号字节，将 ASCII `A`–`Z` 转成 ASCII 小写并累加，累加器从 `(uint32_t)seed` 开始。结果以 64 位无符号值返回。长度为 0 时允许空指针，返回低 32 位 seed。

静态翻译从 x86-64 PE 机器码解码。字节样例新增了对 `MOVZX r32, m8`、32 位寄存器写入清零、`CMP r32, imm`、`OR r32, imm`、`ADD r64, r64` 与 `JB/JA` 的支持。控制流检查跟踪可用的 ZF 和 CF。子集拒绝未建模的载入宽度、部分寄存器写入、符号扩展和依赖未建模标志的分支。

```bash
ANDROID_NDK_ROOT="$PWD/build/android-sdk/ndk/27.0.12077973" \
LLVM_MINGW_ROOT="$PWD/build/fibers/toolchain" \
  bash scripts/build-aot-pe-leaf.sh byte
python3 -B -m unittest discover -s tests -p 'test_aot_pe_leaf.py'
```

产物位于 `build/aot-byte/`。原始 x64 PE 机器码与 QEMU 上的 AArch64 ELF 均通过 1,024 组独立 C 参考值检查，两份输出逐行相同。测试包含 0 和 4096 字节、ASCII 范围边界、高位字节、非对齐地址以及 0、1、UINT64_MAX 和高位非零的 seed。

- Android API 28+ AArch64 上直接运行 `check-android-arm64`。预期退出码 0、1,024 行，stdout SHA-256 为 `9a951e1c87da5911a24984ce496adf589160dd2b79ff39bda2b3193d591ed2e3`。
- 支持 ARM64EC 的 Wine/FEX 或 Windows 上运行 `check-mixed-x64.exe "C:\path\aot-leaf-arm64ec.dll"`。预期退出码 0，打印 `Matched 1024 x86-64 reference cases through ARM64EC DLL`。
- 复用 [通用计时程序](AOT_PE_LEAF.md#windows-混合执行计时)，传入本目录的 `aot-leaf-x64.dll` 和 `aot-leaf-arm64ec.dll` 完整 Windows 路径。其长度参数在本样例表示字节。

已检查 AMD64 DLL 的机器类型和导出，以及 ARM64EC DLL 的机器类型、CHPE 元数据和导出。QEMU、B3110 原生 Android 和 Wine 混合调用均已通过 1,024 组差分。详见[长度扫描和输入分布对照](AOT_SWEEP.md)。
