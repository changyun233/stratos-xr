# PICO 上的 D3D12 OpenXR 试验

[2026-12-24 MSFS 实机 Direct v3 与无桌面 CEF 登录结果](DIRECT_PICO.md#2026-12-24-无桌面-cef-的成功实测)记录了独立的双视图主菜单实测。

2026-12-21，在 [Phase 1 的独立测试容器](PHASE1.md#pico-上的第二次独立测试) 中使用 Steam Win32 版 MSFS 2024 和 PICO Space Pro。以下是双眼兼容性测试。尚未完成飞行验收、眼动四视图、AHB 直连和深度补帧。

## 已测到的边界

- PICO 宿主 OpenXR 日志报告 `gaze=1 depth=1 quad=0`。这些值只反映扩展枚举结果。当前链路用 WinlatorXR 自带的 OXRWXR v41。游戏经 D3D12 渲染左右眼，运行时复制到 X11 预览窗口，WinlatorXR 再将画面交给 PICO。保留原来的 DXGI 4096/5120 MiB 限额、Turnip Gen8 V37 和 map_merge_shim。
- 直接从 ADB 启动 Wine 测试时，WinlatorXR v7 回环通信报 10022。改从运行中的 WinHandler 启动，5 次请求均收到 v7 数据。测试只记录协议与计数。
- Khronos `hello_xr -g D3D12` 测得 2 个视图、有效的位置和方向，检测到头部方向变化。第一轮在第 2070 帧报告 71.61 FPS，前 30 帧不参与统计，P50/P95/P99 分别是 13.89/17.15/24.12 ms。增加独立的运行时计时后，第 1950 帧报告 70.83 FPS。两次均正常销毁实例。该数据只描述示例。
- 19:00 首次向已进入 2D 菜单的 MSFS 发送 Ctrl+Tab。游戏实例创建 D3D12 会话，启动双眼投影。每眼 640×720，颜色格式 29、深度格式 20，单样本。日志记录了左右眼复制与独立的 1280×720 预览窗口。颜色和深度各两条交换链仍是两个视图。日志中的复制条目有抽样，不能换算成游戏 FPS。
- 同一会话持续内存紧张。切回平面后另跑一次示例成功，19:09 再次切 VR 时系统以 LOW_MEMORY 结束了虚拟屏进程。详情见 [Perfetto 报告](../perfetto_analysis_report.md)。新测试将头显内低画质的参数用于 VR，设 TAA 主渲染比例 75%、动态目标 36 FPS。原文件在容器内备份，平面参数保持原值。测到重启后 Steam 自动登录，约 409 秒完成最后一组资源挂载。

## 在同一台调试设备上复测

这些命令依赖已独立配置的 `xuser-4` 和 `.stratos-ui-test` 标记。它们不创建 Steam 会话，不安装 CEF，不修改游戏目录。只连接一台 ADB 设备。准备阶段保持 WinlatorXR 的测试容器及 Steam 正常运行，保持游戏在平面模式。准备文件来自固定版本的 Khronos 示例、DirectXMath 和已有 WinlatorXR 资产。示例借用同一容器中游戏附带的加载器，在自己的目录运行。

```bash
./scripts/build-probe.sh
./scripts/build-hello-xr.sh
./scripts/vr.py prepare
./scripts/vr.py handshake
./scripts/vr.py hello
./scripts/vr.py status
```

构建依赖沿用 [Phase 1](PHASE1.md) 的工具链，LLVM-MinGW 默认从 `build/fibers/toolchain` 读取，也可设置 `LLVM_MINGW`。首次准备会备份 ActiveRuntime 与 D 盘原映射，在测试容器使用私有 D 盘，其他容器不受影响。Winlator 会在每次启动时重建磁盘映射。已验证过同一组二进制后，新会话先执行 `./scripts/vr.py resume` 恢复本次映射。若异常退出留下未关闭的运行时日志，先确认旧进程已退出，再单独归档那一份日志。

示例成功后，等游戏平面菜单可用。切换键是双向的，执行一次就要检查结果。冷启动时 Wine 有时把输入留在 Default 桌面。切换工具只在找到可响应的游戏窗口时激活它所在的 shell 桌面。只读命令不会切换输入。

```bash
./scripts/live-probe.sh progress
./scripts/live-probe.sh window
./scripts/live-probe.sh toggle-vr
./scripts/vr.py status
```

`tools/xr/meter.c` 通过 OpenXR 加载器的协商接口转发调用，保留原运行时处理。仅统计 `xrEndFrame` 成功、带至少两个视图的投影层。每约 5 秒输出一次区间帧率、间隔分位数、提交调用耗时均值和超过 27.78 ms 的帧间隔数。不读取账号、交互内容或画面。按样本数和累计时间换算总 FPS，不对各窗口 FPS 做算术平均。启动和停止事件、窗口尺寸、图形预览复制、画面实际显示、游戏提交速度以及宿主合成刷新率是不同指标。

## 调优与恢复

`./scripts/vr_profile.py check` 检查标题的版本 66 UserCfg。仅在游戏退出、Steam 同步完成时运行 `./scripts/vr_profile.py apply` 或 `./scripts/vr_profile.py restore`。它们操作的是测试容器内的 UserCfg.opt。首次原件为 `xuser-4/.stratos-original-vr.opt`。不修改主机配置。

要撤销运行时试验，先切回平面，确认会话已正常销毁。保持容器运行，执行 `./scripts/vr.py restore`，恢复 ActiveRuntime 和 D 盘映射。独立的测试程序、其专用 Wine DLL 选择以及备份会留在测试容器内。无须卸载 APK 或清除数据。

## 复测认证和显示

- 19:23 第 7725 帧到达 `GlobalFlowLevelState_G::LastFrameInState` 附近，系统再次以 LOW_MEMORY 结束容器。此时尚未建立新 VR 会话。只降低 VR 画质没有消除加载阶段的内存峰值。
- 19:27 在同一测试前缀里使用轻量启动器，独立 Steam Guard 扫码成功。通过 `StratosLight.exe` 给子进程设置带空格的完整客户端路径，避免已注册的桌面 SteamPath 指向另一版本。保留目录及购买校验。19:29 重启无需重新扫码，路径、购买和游戏创建均通过。用户再次点击 Xbox 关联后仍停留在 Authentication in process，没有网页。该路径尚不能代替桌面 Steam 完成 Xbox 登录。
- 19:38 再次运行 D3D12 示例。用户在头显中确认方块悬在立体空间中，转头视角跟随。第 1950 帧记录 71.95 FPS，P50/P95/P99 为 13.89/16.78/18.94 ms。以上视觉确认只覆盖示例。

轻量启动器单独复测时用 `scripts/steam.py probe --vr-test`，结束探测会话后用 `scripts/steam-qr.py --launch --vr-test`。该参数只接受具有专用标记和示例通过记录的测试前缀，默认安装目标不变。两条登录路径分别保留自己的授权。不要转移会话文件。

低内存试验另有 `scripts/vr_profile.py apply --light-mirror`，在同一份原始备份基础上额外调整平面渲染比例到 70%、动态目标到 24，关闭 HDR10。该选项不改变 640×720 的每眼交换链申请。仅在游戏退出后应用，恢复动作与上文相同。

## 游戏立体画面和地图

19:45 重启用户已临时授权的独立 Steam 网页测试容器。未传入关闭 CEF 沙箱的参数。仅在该副本中将网页的 GPUCache、Cache 和 Code Cache 移到私有备份。此前两次未能稳定打开网页，不能确定缓存与失败的因果关系。Steam 自动登录，本次 Xbox 认证通过。19:58:18 游戏记录第 7698 帧，随后用户确认菜单和背景都已恢复。

20:00 通过 Ctrl+Tab 切入游戏自身的 OpenXR 模式。用户确认头显中为立体画面，转头可跟随，仍感到卡顿。VRLow 下每眼颜色 640×720、深度 480×540，菜单 498 个提交间隔共 40.33 秒，12.35 FPS。用户随后打开自由飞行或地图，转场约 6.23 FPS，稳定后约 2.14 FPS。飞行和驾驶舱尚未验收。具体性能数据和试验条件见 [Perfetto 报告](../perfetto_analysis_report.md)。

复测期间使用以下只读命令。若 USB 和无线 ADB 同时存在，先把 ANDROID_SERIAL 设为目标设备。

```bash
./scripts/vr.py measure
./scripts/live-probe.sh progress
./scripts/vfs_times.py
```

- `measure` 只合并当前会话最近 12 个完整窗口。最后一次写入超过 15 秒时拒绝给出实时帧率。`progress` 中的 Asobo 报告可能长时间没有更新。要结合文件时间和实时提交数据判断。
- `vfs_times.py` 对照本机 Proton 前缀和当前测试容器的最后一组已完成的挂载计时。仅在两边都完成相应大型挂载命令后比较。加载过程中读到的可能是小型挂载命令。
- 在 VR 内可以用 `./scripts/live-probe.sh mirror-small` 和 `./scripts/live-probe.sh mirror-restore` 分别缩小和恢复带标题栏的平面游戏窗口。原矩形保存在测试容器的 `C:\stratos-xr\vr\previous-mirror.bin`。实测请求 640×360，游戏接受 810×620，恢复后 1280×693。操作不调整 VR 预览窗口。若无标题栏或存在未恢复的备份，缩小命令会拒绝运行。

## 管线缓存

`configs/container-env.env` 现使用 `VKD3D_CONFIG=no_upload_hvv`。不要附加 `pipeline_library_app_cache`，它使此版 vkd3d-proton 跳过内部管线缓存。启动前应确保容器内的 `C:\stratos-xr\vkd3d-cache` 是可写目录。只对新建的 D3D12 设备生效。游戏和自测分别使用独立的文件名。冷启动期间 `progress` 显示 `.cache.write` 字节数。下次启动检查是否合并为 `.cache`，以及日志有没有驱动不匹配或读写失败。不要从 Linux 主机复制管线缓存。

### 可选的完整 SPIR-V 缓存试验

在设备上的 vkd3d-proton b5cecb26 中，默认内部缓存优先使用驱动标识符。20:35 的菜单复测为 13.36 FPS，用户尝试生涯模式时进入 WORLDMAP_HQ，最后五个完整窗口约 2.03 FPS，随后会话退出。相关限制和时间线见 [Perfetto 报告](../perfetto_analysis_report.md#复测一驱动标识符缓存)。

[vr-spirv.env](../configs/vr-spirv.env) 是独立测试用的可选配置。它保留已有的 interlock 兼容设置，同时对 vkd3d 禁用 VK_EXT_shader_module_identifier，在 `C:\stratos-xr\vkd3d-spirv` 单独保存完整 SPIR-V。不会移除或改写原有的标识符缓存。切回普通配置时重新使用旧目录。

轻量路径可通过 `./scripts/steam-qr.py --launch --vr-test --spirv-cache` 复测。它与用户临时授权的桌面登录容器使用不同的 Steam 客户端，之前在 Xbox 关联界面受阻。此选项不解决登录问题。实际桌面登录复测只在已有的独立副本中给游戏启动环境叠加相同两个参数。请勿在不同驱动版本或 Linux 主机之间复制缓存。

- `./scripts/vr.py cache` 仅检查指定的游戏和示例缓存文件。每份最多读取 72 字节，包括 VKS4 头和第一项的元数据。此操作可在容器关闭后运行。非零算法 UUID 表示标识符模式。只有第一项类型和长度符合要求时才报告 SPIR-V。文件大小不能单独证明命中缓存。
- `./scripts/live-probe.sh sm67` 在有足够内存余量且游戏已运行时，使用与当前模式对应的目录。不同进程使用不同文件名。两次运行可检验示例的跨进程写入与重读。游戏命中效果仍应在同一场景测量。

### 当前实测

USB 复测确认了独立 SPIR-V 文件的写入。21:39 游戏进入 VR，主菜单约 12.56 FPS。用户打开自由飞行地图后，两次约一分钟的窗口分别为 13.65 和 13.43 FPS。每帧提交调用平均约 57 毫秒，仍低于流畅飞行要求。21:45 原地重新进入 VR 时，游戏配置为 85% 渲染比例，保留了这项设置。未进入驾驶舱，未复测生涯模式退出。详见 [完整记录](../perfetto_analysis_report.md#复测二独立-spir-v-目录)。
