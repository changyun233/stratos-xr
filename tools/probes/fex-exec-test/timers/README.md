# FEX 私有执行页失效计时

[计时补丁](../../../../patches/fex/window-private-timers.patch)叠加于现有 `build/private-exec-current`。沿用 `STRATOS_FEX_EXEC_PAGES=1` 和已创建的私有 ProfileStats 页。仅记录进入原写锁并完成局部失效尝试的进程级计数。锁前拒绝仍由现有 `exec_pages` 计数覆盖。该构建是离线备用变体。

## 构建与自测

从仓库根目录运行。需要现有 `build/private-exec-current` 的已校验 ARM64EC DLL 和源码，以及 `build/fibers/toolchain/bin`。脚本创建独立的 `build/private-timers-*`，打印路径并验证新 DLL 的 Wine builtin 标记、导入导出、对齐和固定 SHA-256。

```sh
bash tools/probes/fex-exec-test/timers/build.sh
bash tools/probes/fex-exec-test/timers/test.sh build/private-timers-XXXXXXXX
python3 -B -m unittest discover -s tests -p test_profile_stats_delta.py
```

将第二行目录换成构建脚本打印的路径。自测只使用生成的假件，验证扫描和删除计数、线程并发累计、64 KiB 页布局和原有统计解析。产物 `fexbuild/Bin/libarm64ecfex.dll` 的 SHA-256 为 `e223995953b4ac53c4a0fcca73af097b8403ad448870bbdd3cb066e0f46b551f`。

## 读数与差分

[单页读取器](../../fex-profile-stats/read.py)在扩展存在时输出 `exec_timing.retained` 和 `exec_timing.fallback`，分别是局部成功和持锁验证失败后的整表回退。字段为原始累计值。[差分工具](../../../../scripts/profile_stats_delta.py)使用带相应 SHA-256 和 BOOTTIME sidecar 的同次导出，输出每组累计量的差值 `exec_timing`，以及仅含各阶段纳秒数的 `exec_timing_ns`。两端都没有扩展时省略这两个字段。一端缺失或任何计数倒退时拒绝该对。

```sh
python3 -B tools/probes/fex-profile-stats/read.py sample.bin
python3 -B scripts/profile_stats_delta.py first.bin last.bin
```

## 二进制布局

文件大小 65536 字节。偏移 640 起为 `<8sII24Q>`，magic `STFXTMX1`，版本 1，字节数 208，结束偏移 848。原有 causes、决策和 SHMStats 区域从 256、512 和 4096 开始。全零扩展表示未启用。

按上面两个组的顺序，每组以下 12 个 64 位字段。

| 字段 | 计量边界 |
| --- | --- |
| `attempts` | 完成原 CallRetStack 归还后记一次 |
| `blocks_validated` | 校验到达的 BlockList 键数，含发现错误的键 |
| `blocks_classified` | 进入选择性删除时筛查的 BlockList 键数 |
| `links_validated` | 校验到达的链接记录数，含发现错误的链接 |
| `links_delinked` | 局部删键实际移除的链接数 |
| `keys_erased` | 局部删除前后 BlockList 长度差 |
| `prepare_ticks` | 准入判定和收集页组，计至调用原写锁前 |
| `lock_wait_ticks` | 调用原写锁前至获取后 |
| `validate_erase_ticks` | 锁获取后至验证与选择性删键返回 |
| `clear_local_or_full_ticks` | 原局部 L1/L2 清理或退回整表清理，含已有结果计数 |
| `unlock_ticks` | 原写锁析构前后 |
| `callret_ticks` | 原写锁释放后至 CallRetStack 归还调用结束 |

计时使用既有 SHMStats 硬件计数器，按父页 `counter_hz` 换算。PICO 的已观测值为 19,200,000 Hz。阶段是墙钟成本，包含等待、抢占和固定的时钟检查开销。统计字段在锁外逐个累加，连续快照可能落在一次发布中间。回退整表清除的键和链接不计入局部删除字段。
