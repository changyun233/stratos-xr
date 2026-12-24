# Wine 线程同步与 MSFS 2024 百秒启动

2026-12-24 的 PICO 对照轮确认游戏使用 esync。当前打包产物关闭了 fsync 支持探测，调整 `WINEFSYNC` 本身不会启用它。基线距完整菜单目标仍差约 249–252 秒，目前没有证据表明同步替换能填平这个差距。[实机基线](DIRECT_BOOT_PROFILE.md)

## 当前实现与上游路线

| 路线 | 证据与 PICO 适用性 |
| --- | --- |
| 当前 WCP | 从 WinlatorXR 源资产 `proton-11.0-2-arm64ec-wxr-vr.wcp` 提取 `bin/wineserver` 后，`aarch64-linux-gnu-objdump -d --disassemble=fsync_check_support` 显示函数只有 `mov w0, wzr` 和 `ret`。同一 ELF 有 `do_esync`、`esync_init`、`PROTON_NO_NTSYNC` 和三种后端日志字符串。APK 的 `XServerDisplayActivity` 在环境缺少 `WINEESYNC` 时补 1。另从真机正在运行的 wineserver 核验同一函数，结果相同。 |
| esync | 使用 eventfd 和共享状态减少部分 wineserver 往返。当前 Bionic 包带实现，可作为首个确定后端的对照。量化 FD 数和上限、事件等待及唤醒次数。关闭快速路径的诊断轮已有共享纹理异常先例，先跑短功能测试。[Phase 1 记录](PHASE1.md) |
| fsync | Proton 的共享状态加 futex 实现使用 `futex_waitv`，桌面启动器默认设置 `WINEFSYNC=1`。Direct 走 APK 启动链，仓库 env 模板也不能证明变量已进入进程。优先在同应用上下文用 NDK AArch64 小程序完成有效的共享 32 位等待和唤醒，记录返回码，再判断 Bionic 共享内存配套以及成对重建 wineserver 和 ntdll 的成本。源码中无效参数探测只是初筛。[Valve Proton 11 启动器](https://github.com/ValveSoftware/Proton/blob/proton_11.0/proton) · [Linux futex2 文档](https://docs.kernel.org/html/latest/userspace-api/futex2.html) |
| ntsync | Wine/Proton 的内核对象后端通过 `/dev/ntsync` 提供 NT event、semaphore、mutex 和原子 WaitAll 等语义。先在目标应用身份下验证设备节点可打开及对象创建、等待 ioctl 可用，再做同包切换。节点、内核配置、SELinux 权限和接口版本都影响可用性。内核版本与 ADB shell 的访问结果只能辅助解释。若量产固件不提供接口，排到 fsync 后面。[Linux ntsync ABI](https://www.kernel.org/doc/html/latest/userspace-api/ntsync.html) · [Android GKI](https://source.android.com/docs/core/architecture/kernel/generic-kernel-image) |
| 进程内锁与调度 | 当热点落在 `RtlWaitOnAddress`、SRW lock、`NtYieldExecution`、D3D12 fence 或工作线程队列时，分别量化实际调用栈和唤醒延迟。仓库 Wine 的 `dlls/ntdll/sync.c` 显示进程内地址等待有独立实现。当前 WCP 有 `WINE_FAST_YIELD` 字符串，仅在证实短时反复让步占关键路径、并核对实际分支语义后单独试验。保留严格 TSO。 |

## 真机证据与排序

完整内容、严格 TSO、72 FPS、硬解和按页失效的对照轮中，游戏和 wineserver 均设置 WINEESYNC=1、WINEFSYNC=1，均有 `memfd:wine-esync` 映射。约第 58 秒，游戏有 393 个 eventfd，服务端 3,756 个。设备没有 `/dev/ntsync`。实际运行的 wineserver SHA-256 为 `3f2409da2b09827708e5f7056b0e10b802f24473874ab3082b3cd04b0425538b`，已核实 fsync 支持探测恒为零。eventfd 数量随加载变化，不能用于估算阻塞成本。

[挂载对照](DIRECT_BOOT_PROFILE.md)的五个 VFS4 短窗共约 25 秒。主线程由 wineserver 唤醒 8,272 次，对应休眠合计 1.296 秒。普通工作线程唤醒 1,047 次，对应 4.540 秒。长工作线程另计。优先检查普通工作线程的翻译执行以及它们自身是否被同步拖慢。一次线程唤醒只能标识等待的结束，若只按次数排序会高估 wineserver。上述样本不涵盖后续世界加载，也无法排除 Wine 的间接开销。

## 实验顺序

1. **确认后端。** 在独立 `xuser-4` 前缀中等旧 Wine 正常退出后启动。用 ARM64 ELF build ID 核对设备二进制，记录 Wine server 启动日志（`esync: up and running.`、`fsync: up and running.`、`ntsync: up and running.` 或服务端路径）和必要的环境键。辅助证据为同应用身份下可见的 eventfd、共享对象及实际 futex/ioctl 路径。用最小试验覆盖跨进程事件、WaitAny/WaitAll、超时、APC 与 abandoned mutex，再通过四视图 `hello_xr -g D3D12` 和共享纹理检查。
2. **量化关键路径。** 在原 72 FPS、原硬解、全内容及联网条件下采集长窗口 `sched_switch`、`sched_waking`、CPU 频率，沿用 [boot-wakers.sql](../tools/xr/boot-wakers.sql) 和 [boot-roles.sql](../tools/xr/boot-roles.sql)。按 VFS4 主执行、通知广播、VFS4 到 Start、Start 到响应菜单分别统计主线程运行、排队和休眠。抽样补主线程及唤醒工作线程的带符号调用栈，并对 Wine IPC、内核等待、I/O、GPU fence、提供唤醒的任务分组。同一条依赖链只计一次墙钟时间。避免在计时轮开启高频 Wine 调试日志。
3. **按证据做单变量 A/B。** 若设备同 UID 支持 ntsync，优先同包比较原后端与 ntsync（`PROTON_NO_NTSYNC=1` 可做关闭对照，仍需核对日志）。若当前实际为 esync 或服务端同步、应用上下文的 futex 测试通过且 Wine 等待占比足够，再做成对重建的 fsync 测试，保持 Unixlib/PE 和服务端协议匹配。低成本的现有设置对照先跑功能测试。每个可用配置至少三轮交错运行，匹配缓存状态、频率、温度和账号会话。固定 Start 输入时点并记录响应，报告各阶段及完整菜单中位数和范围，保留失败轮。
4. **按上限淘汰。** VFS3–VFS4 轮询窗口约 119 秒，主线程运行 67.717 秒、可运行排队 23.301 秒，剩余约 28 秒包含所有睡眠、I/O 和观测误差。约第 146–151 秒的短窗中普通工作线程关联约 1.76 秒休眠，单靠唤醒方无法区分事件握手和任务本身。即使整段 28 秒都可省，也只能覆盖全程差距的一小部分。优先查 VFS4 通知和第四组到 Start 的 121–133 秒；若关键路径由真实任务占据，把工时放回任务吞吐和阶段并行化。维持原分辨率、四视图、UMA 限额和启动内容作为验收条件。[实机阶段及限帧对照](DIRECT_BOOT_PROFILE.md) · [百秒启动设计](BOOT_100S_DESIGN.md)

## futex_waitv 内核试验

[独立 AArch64 测试](../tools/android/futex_waitv_probe.c) 在 PICO 的 6.12.58 内核通过。父子进程使用共享匿名映射，子进程同时等两个 32 位字，父进程在第二个字上执行 FUTEX_WAKE。实测 wait_index=1、errno=0、wake_count=1、child_signal=0。仅作为内核能力证据。ADB 的 run-as 环境 Seccomp=0，游戏进程 Seccomp=2，不能相互替代。

2026-12-24 使用 `bash scripts/build-waitv-apk.sh` 构建独立、无权限的调试 APK（min 26、target 28）。确认包名空闲后安装 `build/waitv-app/waitv.apk`，启动 `org.stratosxr.waitvprobe/android.app.NativeActivity`。在该应用 fork 的子进程运行同一等待测试，记录到 `seccomp=2 result=1 wait_index=-1 wake_count=0 child_signal=31 child_status=-1`。子进程遭遇 SIGSYS，测试后已卸载。未在游戏中执行该探测。相同 Seccomp 模式不能保证过滤规则完全相同，但已有证据不足以支持启用 fsync。继续使用 esync，保留现有系统策略。

```bash
ndk=build/android-sdk/ndk/27.0.12077973
"$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang" \
    -O2 -Wall -Werror tools/android/futex_waitv_probe.c -o build/futex-test
dir=$(adb shell 'mktemp -d /data/local/tmp/stratos-futex.XXXXXX')
[[ $dir == /data/local/tmp/stratos-futex.?????? ]] || exit 1
adb push build/futex-test "$dir/test"
adb shell "chmod 700 $dir/test && $dir/test"
adb shell "rm $dir/test && rmdir $dir"
```
