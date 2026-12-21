# PICO Space Pro 上的 MSFS 2024 内存与调度

2026-12-21，PICO OS 6.3.3，Steam AppID 2537590。要回答的问题是第一次打开 VR 后是否有足够内存继续进入驾驶舱，以及当前的卡顿能否用 GPU 负载解释。

## 观测

| 指标 | VR 中画质，19:04 | 重启后平面加载，19:18 |
| --- | ---: | ---: |
| 本地原始文件 | `build/xr/msfs-vr.pftrace` | `build/xr/msfs-flat.pftrace` |
| 内存采样跨度 | 9.675 s | 5.875 s |
| MemAvailable | 40 次均为 0 | 772–1085 MiB |
| 全系统换入页数 | 389685 | 1734 |
| 全系统换出页数 | 484486 | 72209 |
| 全系统重大缺页计数增量 | 413635 | 1790 |
| kswapd0 调度时间 / 有效调度跨度 | 7.081 / 7.691 s | 0.639 / 5.981 s |
| 主线程 CPU 时间 | 1393.5 ms | 3797.2 ms |
| 渲染线程 CPU 时间 | 1057.9 ms | 5498.6 ms |
| Winlator UID 的 GPU 1 活跃时间 / 工作周期跨度 | 6.378 / 7.420 s | 0.726 / 6.496 s |

页尺寸为 4096 字节。第一份记录中全系统每秒换入约 157 MiB，换出约 196 MiB。这些是页计数换算值，包含内存压缩交换，不能当作 UFS 读写量。内存可用量是内核估算值，MemFree 最小仍有 84 MiB。第一份调度数据受 8 MiB 环形缓冲区限制，保留下来的时间窗口比内存计数短。一次 ftrace 设置错误，未使用不可用的 KGSL 事件。GPU 编号来自 gpu_work_period，轨迹没有标注芯片型号。UID 包含宿主合成、Wine 和 Steam 等进程。

另据 Android `dumpsys activity exit-info com.winlator.cmod`，19:09:28 再次切入 VR 时，系统以 `LOW_MEMORY` 结束前台 `:vr_process`。该事件晚于第一份轨迹。随后启用 VRLow、75% 渲染比例、动态目标 36 FPS，重启游戏。第二份轨迹来自平面窗口，不能用于判断 VR 调优增益。

## 复现与判读

用 Perfetto 官方 record_android_trace 在非 root 模式采集，使用技能内置的 trace_processor v59.1。原始文件放在忽略的构建目录，仅供本机分析。首次采集的 10 秒配置在本地 `build/xr/config.pbtxt`。后续使用 [6 秒配置](configs/vr-perfetto.pbtxt)，省去无法分析的设备专用事件。查询见 [pressure.sql](tools/xr/pressure.sql)，包含以上表格的全部查询，已经在两份轨迹上运行。分析其他设备前要重查目标包 UID 和游戏线程。

```bash
umask 077
python3 build/xr/record_android_trace -u -n -c configs/vr-perfetto.pbtxt -o build/xr/new.pftrace
trace_processor query build/xr/msfs-vr.pftrace -f tools/xr/pressure.sql
trace_processor query build/xr/msfs-flat.pftrace -f tools/xr/pressure.sql
```

第一轮内存回收已经占用约 92% 的一个 CPU 核，不能把停顿单独归因于 GPU。第二轮渲染线程在 5.981 秒里占用约 5.50 秒，GPU 活跃比例约 11%，需要继续定位加载阶段的 CPU 工作。两轮阶段不同，不能相减推算提速。游戏帧率单独取 OpenXR 双眼投影提交时间。飞行验证仍需确认可用内存大于 1.2 GB、驾驶舱交帧时间与头部追踪。

## 后续对照

19:23:32 系统再次以 LOW_MEMORY 结束了虚拟屏进程，这次还没打开 VR。故已知内存峰值也会发生在平面加载后期。19:38 在同一容器运行无桌面网页的 Steam 时，用户看到了立体的 D3D12 示例和视角变化。但这个条件下 Xbox 关联页无法继续，不能对比进入主菜单后的显存占用。

## 加载速度对照

同日主机 Proton 和头显各取该游戏最近一次完成的大型资源挂载命令，复测命令为 `./scripts/vfs_times.py`。两个源文件都在 Windows 用户配置目录的 `AppData/Roaming/Microsoft Flight Simulator 2024/VFSTimings.csv`。不同主机的缓存和网络状态未控制，因此这是定位线索。

| 阶段 | Linux 主机 Proton | PICO | 多用时间 |
| --- | ---: | ---: | ---: |
| 主执行 | 31.765 s | 367.197 s | 335.432 s |
| 系统更新 | 0.898 s | 1.746 s | 0.847 s |
| 通知广播 | 7.499 s | 33.493 s | 25.994 s |
| 最后一组命令合计 | 40.163 s | 402.437 s | 362.274 s |

本轮 PICO 的日志在第 468.636 秒结束。最后一组命令耗时约为主机的 10.02 倍，主执行阶段贡献了这组差值的 92.6%。日志不区分执行期间的文件读取、网络请求、转译、忙等和同步耗时，不能把差值全部解释为 CPU 算力。上一轮相同组别耗时 409.2 秒，调低镜像分辨率后没有观察到大幅缩短。

19:55 另采 `build/xr/msfs-loading.pftrace`，用同一份 SQL 查询。该样本晚于大型挂载命令。5.981 秒调度中主线程运行 1.870 秒，渲染线程 4.000 秒。5.82 秒内全系统换入 367 页，换出 0 页，kswapd0 没有运行。UID 在 GPU 1 的活跃时间为 1.127/6.499 秒。这段加载时的停顿缺少内存争用证据。

设备上 `/proc/<pid>/cgroup` 显示 /top-app，`/dev/cpuset/top-app/effective_cpus` 为 0-5，125 个游戏线程均在这个集合内。19:56 实测 policy0 上限 2745600 kHz，policy6 上限 1497600 kHz，频率上限会变动。没有修改系统调度组、频率或散热限制。下次应在主执行期间对挂载线程采样并对照文件访问延迟。

## 首次测得 MSFS 自身的 VR 交帧

20:00，头显内确认游戏为立体 VR，转头能跟随。游戏每眼颜色链 640×720、深度链 480×540。平面主窗口为 1280×693，另有 1280×720 双眼预览窗口。通过 `./scripts/vr.py measure` 统计最近至多 12 个窗口，只计成功提交带双眼投影的 xrEndFrame 返回间隔。最初 498 个间隔用时 40.33 秒，约 12.35 FPS，所有间隔都超过 27.78 毫秒。早期稳定窗口的中位数约 81 毫秒，每次 xrEndFrame 本身平均耗时约 58 毫秒。此调用可包含 GPU 等待、复制和排队等多项时间，不是单独测量 GPU 复制耗时。

20:01 采集的 `build/xr/msfs-vr-low.pftrace` 使用同一份 SQL。5.901 秒内 MemAvailable 为 740–773 MiB，全系统换入 716 页、换出 39 页。5.986 秒有效调度中 kswapd0 只运行 10.6 毫秒。游戏主线程运行 1.260 秒，睡眠约 4.62 秒。游戏渲染线程运行 0.599 秒，睡眠约 5.29 秒。该 UID 的 GPU 1 在 6.496 秒窗口内活跃 5.554 秒。其后 `/sys/class/kgsl/kgsl-3d0/gpubusy` 连续多次接近 99%，是设备级计数。降画质后此阶段 GPU 非常忙，内存换页压力较第一次 VR 明显降低，仍需分别测量应用 GPU 时间和预览合成开销。

## 自由飞行地图为什么只有约 2 FPS

20:02 将游戏平面窗口客户区从 1280×693 缩小到游戏接受的 810×620，预览窗口保持 1280×720。随后用户进入自由飞行或地图。两个场景不同，不能把短时帧率变化归因于窗口大小。20:03 转场期间测得 6.23 FPS，滚动缓存从约 519000 增长到 660272 KiB。稳定后 132 个间隔用时 61.56 秒，2.14 FPS，中位间隔约 466 ms，xrEndFrame 调用本身约 1.3 ms。游戏拥有焦点，系统状态为 Awake。

| 轨迹（均位于本机 build/xr） | MemAvailable | 换入 / 换出页 | kswapd0 调度 | UID 的 GPU 1 活跃时间 |
| --- | ---: | ---: | ---: | ---: |
| msfs-vr-map.pftrace | 1006–1156 MiB | 48640 / 89 | 29.2 / 5984 ms | 1.140 / 5.572 s |
| msfs-map-ready.pftrace | 722–734 MiB | 3008 / 0 | 0 / 5986 ms | 1.182 / 5.568 s |

地图稳定后换页已显著减少，帧率仍是 2.14 FPS。第二份轨迹中主线程运行 310.0 ms，睡眠 5259.0 ms，渲染线程运行 135.8 ms，睡眠 5448.3 ms。与菜单相比，此时 GPU 负载较低。

新增 sched_waking 后，msfs-map-wake.pftrace 中 12 次持续 100 ms 以上的主线程睡眠平均 428.5 ms，均由渲染线程唤醒。渲染线程也有 12 次长睡眠，平均 429.2 ms，均由 ACE 工作线程唤醒。每次唤醒它的那个工作线程在这段时间平均占用 CPU 422.4 ms，覆盖 98.4% 的等待。两段等待重叠。查询见 pressure.sql 最后一段，唤醒者记录在睡眠之后的可运行区间中。旧轨迹缺少 sched_waking，不能据此查询唤醒关系。

另采集 msfs-samples.pftrace。配置见本机 build/xr/msfs-samples.pbtxt，只对当次游戏 PID 采集 linux.perf，99 Hz，5 秒。按同一进程的工作线程 TID 22452 至 22458 取调用栈叶帧，373 个样本落在 0x6fd6a41000 开始的匿名可执行段。该段与相邻段的尺寸和权限符合设备上 d3d12core.dll 的 PE 节布局。用设备上这一版开源 ARM64EC DLL 的 llvm-nm 符号表，将映射内偏移加上首段首选地址 0x180001000，取不大于结果的最近代码符号。热点包括 dxil_spv 的分配、控制流整理和 SPIR-V 输出，以及 LLVMBC 位码读取。匿名段的归属基于布局和符号匹配，设备没有报告 PE 路径。其他运行不能照搬地址或线程号。

## 缓存修正及复测

实际使用的 vkd3d-proton 源码在 libs/vkd3d/device.c 将 pipeline_library_app_cache 映射为 PIPELINE_LIBRARY_APP_CACHE_ONLY。libs/vkd3d/cache.c 的 vkd3d_pipeline_library_init_disk_cache 见到该位会直接返回。旧设置虽然指定 VKD3D_SHADER_CACHE_PATH，内部管线缓存并未启动。改用 no_upload_hvv，补建私有缓存目录。保留原来的显存上限、应用版本和 VR 低画质。20:09 恢复原窗口并正常销毁 XR 实例，20:10:51 宿主进程收到信号 9，未能确认正常关机同步。未主动发送终止信号。

20:16:33 经 Steam 云同步阶段启动游戏，20:17:41 确认写入 vkd3d-proton.FlightSimulator2024.exe.cache.write。20:19 的 msfs-mount-wake.pftrace 在 5.978 秒中，渲染线程、长任务线程和主线程分别运行 5.119、4.457 和 2.246 秒，GPU 1 活跃 0.209 / 5.563 秒。紧接着采集的 msfs-mount-samples.pftrace 中，长任务线程有 202 个叶样本符合上述代码段，其中 48 个落在 dxil_spv::CFGNode::dominates。渲染线程有 208 个样本位于 libc 的 __ppoll。同期仍有视频解码等工作。这是加载期间的多个并发任务，不能把整个 VFS 耗时都算作着色器编译。首次写入、重启后成功读取以及场景中命中缓存需要分别验证。

20:21 的 msfs-mount-late-wake.pftrace 中，渲染线程和主线程在 5.986 秒内分别运行 5.546 秒和 2.903 秒，GPU 1 活跃时间为 0.280 / 5.568 秒。同期未观察到着色器缓存文件继续增长。msfs-mount-late-samples.pftrace 主线程的 216 个样本在与 libarm64ecfex.dll 匹配的执行段中。使用与容器内指纹一致的本机构建分析，热点包括 ConstrainedRAPass::Run、Arm64JITCore::CompileCode、指令解码和 IR 生成。渲染线程的 224 个样本位于 __ppoll。FEX 代码转译缓存与 vkd3d 管线缓存互相独立。此次未更改 FEX 启动设置。

20:24 的 msfs-mount-end-samples.pftrace 又有 179 个主线程样本符合 FEX 代码段特征，仍有寄存器分配和代码生成开销。20:25 读取的 policy0 频率上限为 1996800 kHz，上一轮 19:56 为 2745600 kHz。这只是两个瞬时值，不能单独解释总用时。头显显示黑屏和 0 FPS 时，进程的读计数和累计帧数仍在增长。

20:29 大型挂载结束。主执行 647.772 s，系统更新 2.347 s，通知广播 44.816 s，总计 694.937 s。比先前一次的 402.437 s 多 292.500 s，与首次登录后约 695 秒接近。此轮更改缓存并没有缩短冷启动。主机同一组命令为 40.163 秒，缓存和系统状态未经控制。

同一时间两次在独立进程运行 SM 6.7 自测。首次写入，第二次观察到 Promoting write cache、Mapping read-only cache 和 Parsing stream archive。设备报告 budget=ok、quadVote=pass、移除原因 0。独立的 StratosSM67.exe.cache 文件是 248 字节。游戏的 FlightSimulator2024.exe.cache.write 当时有 951272 字节。这只证明示例读取过自己的缓存。没有从游戏中提取或复制任何着色器。

## 复测一，驱动标识符缓存

20:34 游戏进入 GlobalFlowLevelState_G::LastFrameInState，累计 7860 帧。20:35 在低画质配置中再次创建两眼会话。头五个窗口共 337 个间隔，25.222 秒，13.36 FPS，xrEndFrame 均值 57.97 ms。msfs-cached-menu.pftrace 中可用内存 752–906 MiB，UID 的 GPU 1 活跃 5.547 / 6.496 秒。导入时两个重叠切片被丢弃。切换时主窗口为 1280×720，上轮为 1280×693。菜单仍远低于 36 FPS，不能将差值作为缓存收益。

用户选择生涯模式，游戏在第 9965 帧报告 GAME_WORLDMAP、WORLDMAP_HQ 和 VR_State=Active。最后五个完整窗口合计 55 个间隔，27.031 秒，2.03 FPS。此场景与此前自由飞行地图不同。msfs-cached-map.pftrace 覆盖帧率下降期间，15 次渲染线程长睡眠平均 304.0 ms，唤醒它的工作线程在对应时段平均运行 300.7 ms。UID 的 GPU 1 活跃 1.380 / 5.564 秒。后续 msfs-cached-map-samples.pftrace 中工作线程组有 355 个样本仍在与 d3d12core.dll 匹配的代码段，含 LLVMBC 读取和 dxil_spv 分配操作。说明工作线程上仍有编译开销。没有逐个记录着色器，无法断定每次是否编译同一个着色器。

20:36 末 vkd3d 日志累计 688 条 d3d12_command_allocator_Reset 的未完成提交告警，最后出现一次 vkWaitSemaphores 返回 VK_TIMEOUT。20:36:59 记录 X11 连接中断，20:37:06 宿主主线程向自己的进程发送信号 9，与 XrActivity.closeSession 的结束方式相符。没有查到同次 LOW_MEMORY 记录。这个顺序尚不足以证明是哪一步导致退出，不能用信号 9 代替根因。未重新进入生涯模式或操作存档。

游戏缓存文件一直是 951272 字节。该版本 libs/vkd3d/cache.c 的内部 stream archive 将 VK_EXT_shader_module_identifier 与保存完整 SPIR-V 作为互斥策略。旧缓存头含非零算法标识符。在新的测试目录单独禁用此扩展，保留对 fragment_shader_interlock 的原设置。这样可以检验标识符路径回退是否造成昂贵的重复编译。

## 复测二，独立 SPIR-V 目录

20:39 的启动未观察到游戏创建。21:21 头显重启后改用 USB ADB。Steam 于 21:22:43 启动游戏。同一独立前缀用 [vr-spirv.env](configs/vr-spirv.env) 额外禁用 VK_EXT_shader_module_identifier，保留旧缓存，未改系统驱动。脚本 `scripts/vr.py cache` 读到游戏新文件的首个条目为 SPIR-V。文件为 85685736 字节，约 81.72 MiB。两次 SM 6.7 自测成功，第二次重新映射并解析独立的 1104 字节缓存。未测量游戏跨进程的完整缓存命中率。

大型 VFS 挂载总计 387.198 秒，主执行 353.423 秒，系统更新 1.954 秒，通知广播 31.821 秒。约为主机同组命令的 9.64 倍。21:27 读到 policy0 上限为 3628800 kHz，头显刚刚重启，资源缓存热度也不同，不能把 694.937 秒到 387.198 秒的差值全部归于图形缓存。21:34:40 平面加载后期 MemAvailable 一度为 0。随后达到第 7531 帧，用户确认主菜单和背景可见。

21:39 完成设备枚举后进入 D3D12 双眼会话。每眼颜色 640×720，深度初始为 480×540，后段为 544×612。用户确认已打开自由飞行地图。以下使用各时间窗的实际提交间隔数除以历时。未开始飞行。各窗口均有 100% 的间隔超过 27.78 ms。

| 场景与观测时间 | 间隔数 | 时长 | FPS | 平均帧间隔 | xrEndFrame 平均用时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 菜单 21:40:44 | 761 | 60.57 s | 12.56 | 79.59 ms | 62.12 ms |
| 自由飞行地图约 21:42:15 | 828 | 60.66 s | 13.65 | 73.26 ms | 57.03 ms |
| 自由飞行地图 21:43:23 | 813 | 60.53 s | 13.43 | 74.45 ms | 57.58 ms |

与此前自由飞行地图的 2.14 FPS 相比，两次 60 秒观察都有改善。场景缓存、视角、频率、平面窗口尺寸和测试顺序均未完全控制。未在这一轮重复进入生涯模式，无法推断生涯退出已经修复。xrEndFrame 内部可能同时等待应用绘制、预览复制、排队或显示同步，不能把约 57 ms 全部归给某一项。

| 轨迹 | MemAvailable | 换入 / 换出页 | GPU 1 活跃时间 |
| --- | ---: | ---: | ---: |
| msfs-spirv-menu.pftrace | 507–530 MiB | 1521 / 0 | 5.774 / 6.496 s |
| msfs-spirv-map.pftrace | 448–780 MiB | 85051 / 190942 | 4.112 / 4.640 s |
| msfs-spirv-late.pftrace | 371–548 MiB | 24549 / 19374 | 4.360 / 6.496 s |

转场的第二份轨迹保留了 4.993 秒调度，kswapd0 占 2.602 秒。后两份均未观察到之前渲染线程连续等待工作线程约 429 ms 的模式。第三份包含 6 次主线程由 UI Thread 唤醒的长等待，平均 262.6 ms，期间 UI Thread 平均占用 259.0 ms。短时停顿和内存压力仍存在。

21:44 游戏正常销毁会话，进程继续运行。该会话计量至 3489 个投影间隔，日志中有 3455 条针对同一个分配器的 Reset 告警。未再记录 Vulkan 时间线等待失败。告警计数接近帧数，仍需在预览提交路径上逐次比对队列执行、栅栏完成和分配器复用时序。未绕过驱动同步或修改复位条件。21:45 按用户要求原地切回 VR，第二次创建会话成功，保留当时配置中 85% 的渲染比例。

## 系统窗口和 FEX 缓存

2026-12-21 晚，先用 USB ADB，后切换无线 ADB，使用独立测试容器和已有桌面 Steam 授权。保持 1280×720、Turnip V37、VKD3D SPIR-V 缓存、FEX 2610、MaxInst 500、多块翻译和 TSO。新 APK 使用系统窗口，不创建 OpenXR 会话。只对 MSFS 启用独立的 FEX 代码缓存，参见[启动说明](docs/PHASE1.md#游戏代码缓存试验)。以下只比较 VFSTimings.csv 第四组命令，时间单位为秒。

| 运行 | 主执行 | 系统更新 | 通知广播 | 挂载合计 |
| --- | ---: | ---: | ---: | ---: |
| Linux 主机 Proton | 31.765 | 0.898 | 7.499 | 40.163 |
| 21:22 独占虚拟屏 | 353.423 | 1.954 | 31.821 | 387.198 |
| 21:59 系统窗口，首次完整挂载 | 180.053 | 1.747 | 15.357 | 197.157 |
| 22:40 系统窗口，已有缓存，临时 sysmem | 377.820 | 2.280 | 35.542 | 415.643 |

21:56:47 第一次创建进程，21:57:34 Wine 报 0xc0000005，未进入 D3D12 初始化，留下约 10 MiB 缓存。21:59:09 由同一 Steam 会话重试。第四组于游戏计时 259.570 秒完成。挂载耗时缩短约 49.1%，仍是主机的 4.91 倍。窗口、系统负载、缓存热度与 CPU 频率不同，无法将差值全部归因于 FEX。22:06:23 系统以 LOW_MEMORY 结束调试应用。最后一份游戏报告为第 6630 帧。此轮没有确认可操作的主菜单。

22:08:19 新游戏进程打开既有 FEX 数据库，启动时含索引约 202 MiB。22:12:27 内核记录 vkd3d_queue 的 kgsl:restore gmem timeout，VKD3D 报队列提交和等待返回 -4，游戏停在第 993 帧。恢复焦点后主线程仍等待，正常关闭无响应，结束该测试进程后请求 Steam 正常退出。未取得这轮的第四组计时。

### CPU 和内存

本机原始轨迹位于 build/window。仅对本次游戏进程以 99 Hz 采集 5 秒 linux.perf。下面的分母为能关联到映射的主线程叶帧样本，分子为落在本机匹配的 libarm64ecfex.dll 执行段内的样本。分段通过当次 /proc 进程映射核对。包含编译、查表和其他 FEX 工作，并不能直接换算成缓存命中率。

| 轨迹 | 时间 | FEX 段样本 / 主线程有效样本 |
| --- | --- | ---: |
| mount-cold.pftrace | 22:01:22 | 152 / 187 |
| after-mount.pftrace | 22:05:50 | 64 / 307 |
| mount-warm.pftrace | 22:10:49 | 71 / 90 |

两次挂载采样中均可见 ConstrainedRAPass、CompileCode 和 GenerateIR。22:11:10 采集的 warm-pressure.pftrace 经 [pressure.sql](tools/xr/pressure.sql) 查询，5.790 秒内系统换入 37174 页，换出 138151 页。5.962 秒调度窗口内 kswapd0 运行 1.670 秒，主线程运行 2.174 秒，可运行但等待调度约 2.764 秒。渲染线程运行 3.613 秒。该采样期间主线程只在 CPU 0–3 上运行。稍后读到进程可用范围在 foreground 的 0–3 和 top-app 的 0–5 间切换。未改系统调度或内存策略。

### 启动诊断补充

22:16 临时在测试快捷方式中使用 `TU_DEBUG=noconform,sysmem`，只切换 Turnip 渲染模式。第一次 Steam 已自动登录但没有创建游戏。客户端正常退出后，将网页的 Cache、GPUCache 和 Code Cache 移到同一容器的私有备份目录，保留账户数据。22:19:51 创建游戏进程。已通过进程环境确认 sysmem 生效，未更改系统驱动。

22:22:49 Android 的焦点在 XServerDisplayActivity 上，Wine 输入桌面却为 Default，AceApp 在 shell。22:23:19 用 `scripts/live-probe.sh focus` 恢复并复查。该独立探针的导入表包含 SwitchDesktop 和 SetForegroundWindow，不包含 SendInput。22:24:15 SurfaceFlinger 列出最近 127 次提交，跨度 2.833 秒。这是窗口提交频率，不能证明画面内容或实际游戏帧率。截至 22:27:03 同一进程只完成两组 VFS 命令，游戏报告仍为 BOOT_INIT，未发现本轮 VKD3D 设备丢失。此结果不计入大型挂载或菜单耗时。sysmem 没有作为默认设置提交。

### 无线 ADB 复测

PICO CLI 空间截图确认之前停在意外退出提示。22:35:49 Android 记录应用在后台因 CPU 使用过高退出（EXCESSIVE RESOURCE USAGE / EXCESSIVE CPU USAGE）。22:38:46 左右重新启动同一窗口和测试容器，Steam 自动登录。22:39:32 观察到游戏进程，22:40:23 Wine 报 `0xc0000005`，该进程退出。本次保留 V37、sysmem、SPIR-V 和 FEX 缓存，没有启动 VR。

22:40:36 在同一 Steam 会话中观察到重试进程。22:42:11 复查 Wine 输入桌面已从 Default 切回 shell。22:42:18 的截图中能看到 Continue / Safe Mode，游戏窗口探针同时报告 `dialogs=0`。用窗口四角做透视变换，系统键盘按钮中心的回投误差小于 1 像素。直接触摸后确认来宾鼠标落在 Continue 中间，但光标隐藏。只在前台为游戏、指针在已校准按钮内时，通过临时探针向 Wine 发送相对鼠标移动。截图确认 Continue 已高亮，22:44:31 点击。没有自动选择启动选项的常驻逻辑。

从首次观察到该进程至点击约 235 秒，包含游戏初始化和至少 133 秒的提示等待与校准。以下时间从点击开始计，另用游戏内部 VFS 记录比较挂载。截图时刻是观测上界。

| 设备时间 | 点击后 | 画面 |
| --- | ---: | --- |
| 22:44:43 | 12 秒 | 2% Registering packages |
| 22:45:17 | 46 秒 | 7% Activating packages |
| 22:46:32 | 121 秒 | 9% Activating packages |
| 22:47:39 | 188 秒 | 11% Activating packages |
| 22:48:36 | 245 秒 | 12% Activating packages |
| 22:50:19 | 348 秒 | 15% Activating packages |
| 22:51:25 | 414 秒 | 19% Loading packages content |
| 22:52:07 | 456 秒 | 37% Loading SimObjects，623 / 1229 |
| 22:52:36 | 485 秒 | 48% Loading SimObjects，1148 / 1229 |
| 22:53:02 | 511 秒 | 50% Loading world data |
| 22:53:36 | 545 秒 | 67% Loading world data |
| 22:54:14 | 583 秒 | 68% Loading world data |
| 22:55:17 | 646 秒 | 78% Loading unusually long，已生成 Report-loading.toml |

约 22:51:39 第四组挂载结束，游戏时钟为 10m:08s.932ms。该组耗时 415.6428 秒，是 Linux 主机同组的 10.35 倍。两端的 build 不完全一致。主执行耗时相差 346.055 秒，占这一组总差值的 92.2%。本轮未复现 21:59 的 197.157 秒，不能据此推断缓存使启动稳定提速。22:52:15 的 window-postmount.pftrace 中主线程只有 9 / 102 个有效叶帧在 FEX 段，需将挂载前后的开销分别分析。

22:47:29 采样时，游戏报告已有 350 秒未更新，仍显示第 0 帧和 BOOT_INIT。画面和主线程 CPU 时间均在推进。第三组 VFS 用时 8.3332 秒。FEX 的两个缓存文件仍由该进程打开。22:45:52 的 window-continue.pftrace 中主线程 218 / 295 个有效叶帧落在 FEX 段，22:49:35 的 activate-late.pftrace 中为 154 / 202。两次最大的已识别 FEX 热点都是 ConstrainedRAPass::Run。

22:47:52 的 continue-pressure.pftrace 留下 5.953 秒调度数据。主线程在 CPU 0–5 共运行 3.307 秒，可运行但等待调度 2.042 秒。渲染线程运行 3.912 秒，游戏的 8 个 av:h264 解码线程并行合计运行 6.223 个 CPU 秒。系统在 5.862 秒内换入 377 页，换出 2243 页，kswapd0 占用约 57 毫秒。此次采样期间换页远少于 22:11 的采样。两个片段的相对启动进度、负载和设备状态不完全一致，无法将差异归因于单一配置。

### 普通窗口加载后期的内存峰值

22:54:26 的 window-world.pftrace 中主线程有 38 / 180 个有效叶帧在 FEX 段。22:54:48 进程报告 `LOADING_FULLCHAPTER`，帧计数 12556。至 22:55:07 的 19 秒里，该进程 `read_bytes` 增加约 913 MiB，可能包含换页相关的读取。22:55:31 观察到 `GlobalFlowLevelState_G::LastFrameInState`，帧计数 12782。未确认菜单画面。

| 时间 | 系统可用 MiB | 系统剩余交换空间 MiB | 游戏 RssAnon MiB | 游戏 VmSwap MiB | Steam 及网页进程 RssAnon + VmSwap MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| 22:55:00 | 247 | 10116 | 2304 | 3371 | 3679 |
| 22:55:05 | 1219 | 8767 | 908 | 4840 | 3679 |
| 22:55:25 | 853 | 7698 | 220 | 6034 | 3678 |
| 22:55:41 | 867 | 6493 | 118 | 6755 | 3678 |

22:55:44 系统记录 `swap_low:1` 和 `POLICY_SWAP_THEN_KILL`，随后以 critical pressure 为由关闭 Winlator。22:55:45.357 Android 记录 `LOW_MEMORY`，importance 为 100。从 Continue 至退出约 11 分 14 秒。末次仍有 6493 MiB 剩余交换空间，不能据此判断还能分配多少 GPU 内存。表中最后一列包含大量已换出的页，不可当作等量物理内存。后续可用 [watch 命令](docs/PHASE1.md#运行状态)同步观察两类进程的常驻及换出量。

测试结束后将试验快捷方式备份至容器私有目录，移除其临时 `TU_DEBUG=noconform,sysmem`，保留普通窗口、FEX 和 SPIR-V 缓存。未调整系统回收策略、图形内存限额或 VR 配置。临时探针与空间截图已清理。
