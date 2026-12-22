# 当前线程执行断点的自有 PE 对照

只使用本程序的一个线程、静态代码和一个四字节变量。目标是项目的 Wine ARM64EC 当前线程上下文接口。构建只需要已有的 LLVM-MinGW 和 Python 3.10 以上版本，产物仅导入 KERNEL32。

```sh
bash tools/probes/fex-exec-test/build.sh
python3 -B tools/probes/fex-exec-test/check.py --self-test
python3 -B tools/probes/fex-exec-test/check.py /path/to/exec-pages-test.bin
```

产物在 `out/StratosFexProfileProbe.exe`，与线程统计探针共用受支持的文件名，两份程序用途不同。目标目录需预先存在。报告用 `CREATE_NEW` 创建 `C:\stratos-xr\exec-pages-test.bin`，同名旧文件会令进程以 1 退出。比较两次独立运行时分别保存报告和统计文件，核对进程退出码 0 及对应的 112 字节报告。校验器自测只验证数字格式和期望值，不能验证目标机异常投递。

程序每轮连续写入以下 DR0、DR1 组合，每次设置后用相同调用点顺序调用 A、B、C、跨页函数及写入函数两遍。A 与 B 在同页，C 在另一页。跨页函数有一条跨越 4 KiB 边界的 LEA，目标 D 是下一页块内的第二条指令，外部调用进入前页。W 对本程序四字节对齐变量设置写入监视。各个阶段均核对当前线程寄存器回读。每次预期异常都检查事件位置、RIP、DR0–3、DR6 状态位与 DR7。

版本 2 的四个执行断点都指向专用的单字节 NOP。探针在启动与每次异常时均核对目标字节是 0x90，异常处理器保持寄存器配置并仅将 RIP 增加一，所有计算指令仍须执行。写监视在存入预期值后从下一条指令继续。此版本不验证 RF 的一次恢复语义。PE 的 SHA-256 为 `8de22bea56c5327bf7e321d587b99dc228a1603fa18d597bb1fa53cf336d22a0`。

## 版本 1 的 RF 对照失败

初版 PE 的 SHA-256 为 `9e65f0124e12f9520ab082ddcd0f4f6aed0d377944d0c03829241ff09124a94a`。执行目标为普通指令，异常处理器置 RF 并在原 RIP 恢复。未启用局部失效的 profile-causes 对照返回 status 20，round 0、phase 1、leaf 1、configs 2、flushes 0、calls 10、hits 1、sum 675、mask1 1。首次命中已通过位置与寄存器核对，该调用尚未返回时发生另一次单步异常。该状态码不能证明两次 RIP 相同，也无法单独判定 RF 在哪一环丢失。此结果不能归因于局部失效候选。

[FEX 的 SyncThreadContext](../../../build/profile-causes-current/fex-src/Source/Windows/ARM64EC/Module.cpp#L759) 在上下文缺扩展标记时只保留 OF、CF、ZF、SF 和 TF 的输入值，其他位从 JIT 状态重建。其中包含 RF。具备 CONTEXT_CONTROL 时，[LoadStateFromECContext](../../../build/profile-causes-current/fex-src/Source/Windows/ARM64EC/Module.cpp#L475) 把恢复标志转成一次性的 resume_flag_rip。[后端](../../../build/profile-causes-current/fex-src/FEXCore/Source/Interface/Core/JIT/MiscOps.cpp#L125) 将它与指令位置比较。初版报告没有保存扩展标记或 RF 位，以上只是需要另行验证的条件。

## 版本 2 验收

| 阶段 | DR0 | DR1 | 每遍预期 DR6 命中掩码 |
| ---: | --- | --- | --- |
| 0 | 关 | 关 | 无 |
| 1 | A | 关 | 1 |
| 2 | B | 关 | 1 |
| 3 | B | B | 3 |
| 4 | 关 | B | 2 |
| 5 | 关 | C | 2 |
| 6 | C | D | 1、2 |
| 7 | 关 | D | 2 |
| 8 | D | 关 | 1 |
| 9 | B | A | 2、1 |
| 10 | W | 关 | 1 |
| 11 | A | 关 | 1 |
| 12 | 关 | 关 | 无 |

阶段 3、7、12 两遍之间分别对本进程 B、跨页范围及 B 调用 FlushInstructionCache，不改写代码。8 轮合计应有 104 次设置、24 次主动刷新、1040 次函数返回、208 次异常，结果总和 605800。掩码 1、2、3 分别出现 112、80、16 次。报告只含整数，按 28 个小端 DWORD 布局，字段顺序见 [check.py](check.py) 的 NAMES。对照成功说明这些路径的结果一致，是否实际采用局部失效仍需结合独立 FEX 计数。

| 状态码 | 含义 |
| --- | --- |
| 1、2、3 | 新文件创建、静态布局或异常处理器安装失败 |
| 10、11、12 | 读取上下文失败、读回值不符或写入上下文失败 |
| 13、14 | 主动刷新或移除处理器失败 |
| 20、21、22、23 | 多余异常或位置不符、寄存器不符、写监视时变量值不符、非预期 NOP 目标 |
| 30、31、32 | 函数选择异常、命中数错误、运算结果错误 |
| 99 | 报告写入或持久化失败 |
