# 启动 Perfetto 采样质量复核

`boot_profile.py` 使用本地 Perfetto **v59.1** 检查保存的 trace、同轮 PICO 创建记录和数字 `watch-boot.sh` 记录。查询只返回时钟、计数、时长、CPU 编号、数值化事件类型和 `perf_session` 编号。它验证 profile 质量，不给游戏启动或帧率判定。

## hw39 复核

| 采样 | 进程年龄区间（秒） | Timebase | 主线程映射叶 / 完整展开 | 结果 |
|---|---:|---|---:|---|
| init | 16.732–21.711 | `cpu-clock` | 488 / 0 | 启动前段叶样本 |
| mount | 135.837–141.823 | 调度 | — | 第四组内约 5.41 秒主线程调度覆盖 |
| middle | 168.501–173.451 | `cpu-clock` | 359 / 15 | 第四组内叶样本 |
| later | 252.898–257.878 | `cpu-clock` | 320 / 7 | 第四组内叶样本 |
| world | 384.807–389.767 | `cpu-clock` | 174 / 23 | 第四组之后，菜单未确认 |
| cycles | 653.048–658.041 | cycles | 431 / 89 | 一个 timebase，2344 个 per-CPU 计数点 |
| instructions | 713.132–718.128 | instructions | 460 / 99 | 一个 timebase，2335 个 per-CPU 计数点 |
| pair | — | — | 0 / 0 | 727 字节，仅时钟和元数据 |
| pmu | — | — | 0 / 0 | 730 字节，仅时钟和元数据 |

`pair` 和 `pmu` 均只有时钟及元数据，trace 时间边界是 `[0, 0]`，无 perf 样本、计数点和调度行。两份结果为 `metadata_only`。是否有效以表中实际记录和覆盖为准，与文件大小无关。

| 同一文件内的独立 timebase | 年龄区间（秒） | cycles / instructions per-CPU 点 | cycles / instructions 主线程映射叶 | 两者共同时间范围内映射叶 |
|---|---:|---:|---:|---:|
| dual | 735.156–740.162 | 1129 / 1115 | 210 / 218 | 204 / 218 |
| paired | 768.543–773.551 | 1092 / 1120 | 184 / 246 | 178 / 243 |
| combined | 825.558–830.547 | 1099 / 1123 | 192 / 206 | 185 / 206 |

三次测量的两事件各用独立 `perf_session`，捕获配置为各 47 Hz。`combined` 也有调度及同轮采集侧车。其主线程调度行覆盖约 4.969 秒，记录运行 **4.265 秒**，可运行等待 **0.212 秒**。主线程运行于 CPU0–5，频率事件只见于 CPU6–7。`dual`、`paired` 和 `combined` 的 events 均为 per-CPU 计数器，轨道未归属主线程 `utid`。同窗有两种有效叶样本只证实采样来源与时间覆盖。独立的主线程样本数和 per-CPU 累计值均不提供线程 IPC。

## 如何解读报告

- `mapped_leaf_samples` 要求叶帧有带有效长度的映射记录及非负相对位置字段。`complete_stack_samples` 额外要求未报告 unwind 错误。已映射的叶仍可能来自部分调用链，`init` 就是这种情况。`seconds_seen` 是从 trace 起点计算、有映射叶记录的秒桶数量，另有首末样本、样本 CPU 和最大间隔。它们描述采样覆盖，不能替代线程执行时间。
- `perf_tracks` 分别报告 kind、session、timebase、scope 及计数点。`hardware_timebase_overlaps` 要求不同 session 各有有效硬件 timebase，并各有主线程映射叶落在同一个共同时间范围内。它不把 followers、没有样本的计数轨道或不同 trace 的结果选作独立同窗事件。`thread_ipc` 始终为 `null`。
- 时钟必须有至少两个不同的 BOOTTIME snapshot，且 `trace_ts - clock_value` 一致。hw39 有效文件均为 0 ns 差。脚本使用明确的 `tid=pid` 唯一实体，若 trace 知道所属进程，其 PID 不可冲突。没有 `.capture.json` 时，调用者须提供已配对的同轮 watch 和启动记录，并由最后一个有效存活观测限制轨迹末端。侧车存在则校验 PID、启动 tick、构建号、时钟、文件大小和前后墙钟界。文件大小用于复核记录，无法证明字节完整性。
- `vfs4` 仅用于完全处在已核对的第 3 组至第 4 组 BOOTTIME 区间内的轨迹。hw39 第 4 组直到约 354 秒才首次被数字轮询看到。`post_vfs4_menu_unconfirmed` 表示进入第四组之后，但还没有完整菜单证据。它不保证所见画面或用户输入状态。

## 复算

`TP` 指向已经安装的 v59.1 本地二进制。脚本以只读方式传入已有 trace，不启动录制、客户端或游戏。

```bash
python3 -B scripts/boot_profile.py --trace-processor "$TP" \
  build/full/hw39.json build/pages/hw39.log \
  build/window/hw39-{cycles,pair,pmu,instructions,init,middle,later,world,mount,dual,paired,combined}.pftrace
python3 -B -m unittest discover -s tests -p 'test_boot_profile.py'
```

所有输入均有已对齐的 profile 或主线程调度证据时退出 `0`。任一文件没有有效证据、对齐被拒绝或查询失败时退出 `1`，仍输出其余文件的结果。无效命令行或启动记录退出 `2`。单元测试通过合成 SQLite 表执行同一条数值 SQL，并独立检查时钟、空文件、线程归属、调度覆盖和两种独立事件的共同采样范围。

### 新的双采样和符号复核

```sh
python3 -B scripts/record_boot_profile.py build/full/hw40.json build/window/hw40-mountpmu.pftrace --sched
python3 -B scripts/boot_profile.py --trace-processor "$(command -v trace_processor)" \
    build/full/hw40.json build/pages/hw40.log build/window/hw40-mountpmu.pftrace
for sid in 0 1; do
    python3 -B scripts/fex_samples.py build/core-lto-current/fexbuild/Bin/libarm64ecfex.dll \
        1042 0x6ffc411000 build/window/hw40-mountpmu.pftrace --session "$sid"
done
```

示例只适用于该次运行。重新录制必须换用同轮启动记录和新文件名，使用 ANDROID_SERIAL 选择设备。采集前后验证进程身份和原有保护设置，不启动 Simpleperf。传入 `--sched` 会同时记录设备调度，不需要调度时可省略。输出文件须保留在本地。先检查各流的事件名和主线程映射叶覆盖，再根据本轮 FEX 映射基址、匹配 DLL 和 session 编号分别做符号分类。各流有各自的分母，禁止混合成一种 CPU 时间占比。

### 主线程调度期间的 CPU 频率

`main_frequency.weighted_khz` 按主线程在各 CPU 上实际运行的时长加权。`covered_ns` 只累计有频率记录覆盖的运行时间，需和 `main_sched.running_ns` 一起看。每个 CPU 的 cpufreq 值延续到该 CPU 的下一个观测点。首个观测之前、末个观测之后、非正值和同 CPU 同时刻的冲突值均不计入。没有覆盖时均值为 null。该值是内核频率记录的估计，不能替代硬件周期计数，也不能用来线性折算启动用时。
