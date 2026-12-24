# ARM64EC 启动优化候选

现有证据支持先测公开组件的整批处理接口，再决定是否替换实现。自编叶函数的真机结果给出了明显的输入规模效应。现有游戏采样尚未证明 zlib、通用字符串比较或混合派发位于 VFS4 的启动关键路径。这里的 ARM64EC 候选指从公开源码原生构建可互操作的 PE，以及在 Wine/FEX 的公开实现内优化调用路径。

## 混合调用的成本来自哪里

x64 调用 ARM64EC 时，经模拟器进入入口 thunk 并重排参数。ARM64EC 调用可能为 x64 的目标时，调用检查器识别目标，必要时走出口 thunk，将参数整理为 x64 约定后进入模拟器。直接调用、IAT 和函数指针的路径有区别。签名、栈参数、返回类型、回调方向都可能改变成本。Wine 11 的 `signal_arm64ec.c` 装配自己的调用检查器，并从模拟器解析 `ExitToX64`。FEX 的 Wine/ARM64EC 前端和 Linux ELF 的 thunk 机制是不同实现。微软 ABI 文档说明路径和兼容要求，PICO 上的耗时需要用实际 Wine/FEX 配对测定。 [微软 ARM64EC ABI](https://learn.microsoft.com/en-us/windows/arm/arm64ec-abi) · [Wine 11.0 ARM64EC 源码](https://github.com/wine-mirror/wine/blob/wine-11.0/dlls/ntdll/signal_arm64ec.c) · [FEX 2610 前端源码](https://github.com/FEX-Emu/FEX/blob/14c92681f4d62cf84d901460e0358de09c8847a7/Source/Windows/ARM64EC/Module.cpp) · [FEX 的 ARM64EC 架构说明](https://wiki.fex-emu.com/index.php/Development:ARM64EC)

在 B3110 的三次独立进程中，x64 调用端加载同一自编算子的两份 DLL。8 项时每调用中位数为 x64/FEX **19.06 ns**、ARM64EC **100.37 ns**，1024 项时分别为 **1730.85 ns** 和 **816.74 ns**。本机归档 `build/aot-pe/mixed-device.txt` 与记录表一致。测量包含各实现计算、循环和派发成本。8 项的约 81 ns 差值只用于描述这个比较。首轮两档输入无法定位交叉点或测出固定 thunk 延时。后续已补充[长度扫描、分流和 zlib 解压真机数据](AOT_SWEEP.md)。 [本地实验与限制](AOT_PE_LEAF.md)

适合批量化的位置是拥有整个公开调用方的原生组件。让一个入口消费完整缓冲区、目录查询批或字符串列表，同时保留需要返回 x64 的回调。将细粒度循环放在一次边界以内，比给每个元素增加原生入口更有希望。内部帮助函数可以保留为编译期可定向的同模块调用，继续使用编译器和加载器提供的互操作、异常展开与间接调用保护。

## 候选与本地证据

| 候选 | 可以先测什么 | 已有证据与限制 |
| --- | --- | --- |
| Wine/FEX 调用边界 | 在隔离的自编程序中分开计数 FEX 转入原生、Wine 检查器分流和原生返回 x64。记录调用方向、公开入口以及区间内分布，比较调用本身和整批执行 | 本机 `build/boot-ir/stage-hotspots.json` 的 VFS4 普通工作线程有 2146/2347 个 CPU 周期叶样本落在 FEX 代码区，LOADMEM 589/2347，LOADMEMTSO 287/2347。该汇总没有调用方向和运行次数。挂载后主线程还有未分类 FEX 发射成本。优先补计数，再决定布局或跨界优化。 [阶段归档分析](BOOT_STAGE_HOTSPOTS.md) · [现有 FEX 统计](FEX_PROFILE_STATS.md) |
| zlib-ng 兼容模式 | 以现有 Wine zlib ARM64EC DLL 为基线，用同一公共 zlib API 测兼容模式。确认 Win32 PE 架构、导出、Windows 数据布局和运行时 CPU 特征路径。分别比较 x64 stock、ARM64EC stock、ARM64EC zlib-ng | `build/middleware-arm64ec/zlib.dll` 和校验清单证明候选构建存在。现有开关同时更换 zlib 和两个桩，无法分离因果。我检查了 `build/boot-ir` 的报告、`build/boot-sol/analysis` 与本机测试摘要，未找到可定位到游戏实际 zlib 入口的调用次数、字节量或独立 A/B。无样本也可能来自采样覆盖、静态链接或解析限制。zlib-ng 有 AArch64 Neon inflate 拷贝和 ARM CRC 实现，上游文档的 ARM/AArch64 模式仍需通过本地 ARM64EC 构建和测试。 [现有构建](../scripts/build-middleware-arm64ec.sh) · [上游兼容选项](https://github.com/zlib-ng/zlib-ng) · [上游 ARM 特征选择](https://github.com/zlib-ng/zlib-ng/blob/develop/arch/arm/arm_features.c) |
| libdeflate 整块解压 | 用自有测试数据或本项目公开调用方已知的独立块验证。按格式、块大小、压缩比和输出缓冲容量分组，测峰值内存与尾延迟 | libdeflate 的 API 处理完整缓冲，适合调用方已掌握块边界与输出上界的场合。zlib 的流状态、刷新、部分输入输出和预置字典仍走原路径。当前游戏归档没有证明可整块处理的动态入口。 [libdeflate 上游](https://github.com/ebiggers/libdeflate) |
| 字节比较、路径和 strings | 先用 Arm Optimized Routines 给公开组件的字节比较建立性能对照。在调用方原生批内比较多个键，同时覆盖短串、早期失配、长公共前缀、页尾和对齐 | Wine 路径探针的 2048 次未命中触发 1,060,864 次 libc `readdir`，归因涉及另一轮目录枚举、UTF-16 转换、大小写及短名语义。等价性反例表明合并两次可变目录观察会漏项。普通 `memcmp` 或 `strcmp` 也无法代替 Wine 的路径语义。现有游戏归档的渲染线程 libc 样本主要落在 `__ppoll` 与 `ppoll64`，缺少选择字符串替换的调用证据。 [Wine 目录查找及反例](WINE_DIRECTORY_LOOKUP.md) · [本机阶段采样](BOOT_STAGE_HOTSPOTS.md) · [Arm memcmp](https://github.com/ARM-software/optimized-routines/blob/master/string/aarch64/memcmp.S) · [Arm strcmp](https://github.com/ARM-software/optimized-routines/blob/master/string/aarch64/strcmp.S) |

## 验证顺序

1. **测定边界和批大小。** 延用现有独立调用端，增加 x64→x64、x64→ARM64EC、ARM64EC→ARM64EC、ARM64EC→x64 四个配对。用保留可观测返回值且禁止内联的极简叶函数，分别测试固定签名的导入和取址调用，再由单次边界处理 1、8、16、64、256、1024 项。用独立自编回调测反向切换，固定 FEX 版本、同核条件和预热策略，交替两种实现并报告每次调用的中位数、尾部和正确性。把极简入口差和目标内核的工作量曲线分别记录。
2. **先取用量，再替换单个组件。** 在独立 Wine 测试前缀，对公开模块归属按映射和构建标识验真。针对真实加载的 zlib 导出，在诊断运行中只记录合计调用数、输入输出大小桶、返回码和阶段。若命中入口，单独比较现有 ARM64EC zlib 与兼容构建，保持两个桩、加载器行为和其他模组固定。覆盖流式多次调用、重置、字典、截断、空输入、小输出缓冲、异常返回和分配回调，检查 `z_stream` 大小、调用约定、导出及既有 Wine builtin 的签名和加载路径。
3. **验证启动关键路径。** 性能对照关闭有成本的逐调用探针，固定内容状态、FEX 缓存冷暖、网络、VR 模式和亲和性。按仓库已有启动流程记录从进程创建到 VFS3、VFS4、Start 和可交互菜单，区分 CPU 周期、调度等待和 I/O。按观测到的调用规模分布加权微基准，并以同轮关键路径和成对阶段计时验证。未找到独立入口、短批收益在边界上被耗尽或启动阶段时间未改善时，将候选保留在合成测试。 [阶段定义](BOOT_STAGES.md) · [FEX 启动采样流程](BOOT_JIT_PROFILE.md)

## 现有 ARM64EC zlib 的单变量开关

在已验证的 Direct xuser-4 配置中，构建中间件，然后以独立开关执行同一游戏启动流程。

```sh
bash tests/test-middleware-arm64ec.sh
python3 -B scripts/xr_direct.py --game-webview --arm64ec-zlib-only
```

该开关使用当前 Wine zlib 源码构建的 ARM64EC DLL。游戏启动器只从产物清单选择 `zlib.dll`，核对 Wine builtin 签名和上传前后的 SHA-256，然后把专用 `files/imagefs/home/xuser-4/direct-zlib-only` 加入本轮 DLL 搜索路径，并配置 `zlib=b,n`。专用目录存在额外内容或符号链接时中止。加载实验结束后恢复快捷方式。下次启动省略此参数即使用常规路径。它与同时启用 Aftermath 和 Tobii 桩的 `--arm64ec-middleware` 互斥，`--10x` 不启用它。

本机检查验证了 ARM64EC PE 头、94 个导出、Wine builtin 标记，以及同一 zlib 源码在宿主 ASan/UBSan 下的流式与便捷 API 压缩解压往返。零初始化的 `z_stream` 现在通过 `deflateInit` 和 `inflateInit` 安装默认分配器。独立开关的测试覆盖参数互斥及专用目录的残留拒绝。尚未验证 B3110 上该 DLL 是否被游戏进程加载、实际调用或改善启动时间。设备复测时，先核对游戏进程映射是否来自 `direct-zlib-only/aarch64-windows/zlib.dll`，再与省略开关的同条件运行比较。 [中间件测试](../tests/test-middleware-arm64ec.sh) · [Direct 启动流程](DIRECT_PICO.md)
