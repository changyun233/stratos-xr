# PICO 普通窗口性能测试

本轮测试 Steam 版 MSFS 2024 在 PICO Space Pro 上本地渲染的 2D 游戏画面。保持系统可移动窗口、PICO 输入法和空间环境。只在已完成账号授权的独立容器内运行。进入应用前后不创建 VR 会话。

当前优先把进程创建至可交互主菜单的完整时间压到约 **100 秒**，同时保留主机 2 倍的独立对照。上界不超过 100 秒才记录为通过。分段和误差的复核方法见[完整启动计量](BOOT_STAGES.md)。达到启动目标后再处理主菜单帧率，最后处理自由飞行地图和游戏内帧率。现阶段只测启动，保留既有的地图和菜单记录。

## 分工

| 责任 | 本轮模型 | 交付与边界 |
| --- | --- | --- |
| 调研和方案设计 | GPT-6.3 Astra | 确认呈现路径和瓶颈，提供上游证据、计时点、对照实验及预期误差。只在独立目录构建。 |
| 开发 | GPT-6.3 Astra | 修正媒体会话关闭和窗口纹理的生命周期，保留失败时的回退路径。每个候选改动可独立撤销。 |
| 测试与评估 | GPT-6.2 Sol | 根据事先固定的判据实现和复核统计，覆盖卡顿、短样本、失焦、旧文件、进程重启及回退。开发组不自行宣布通过。 |
| 集成与设备操作 | 主代理 | 唯一操作 ADB 的角色。负责备份、选场景、核查画面、记录性能和决定采用或回退。设备同一时间只运行一个测试。 |

## 统一条件

- 1920×1080 普通窗口，TAA、主次缩放均 100%，关闭动态画质与帧生成。保持既有桌面图形预设、纹理、细节距离、阴影和其他画质设置。独立检查游戏选项、WSI 输出和交换链图像。后两项无法单独证明内部渲染分辨率。
- DXGI 独立和共享内存限额为 4096 和 5120 MiB。保留映射合并、文件页共享、TSO、游戏专用 FEX 缓存和 VKD3D SPIR-V 缓存。记录 Android 前台状态及系统回收。降低分辨率、换成串流、合成补帧或只测启动视频都不能通过。
- 第一段测地球背景和按钮均完整的主菜单。第二段在自由飞行地图选 Cessna 172 Skyhawk，核对左上机型卡片，保持默认全局视角静止。本轮实机为 G1000 Cargo，实时条件，不设置起降地。两段均不启动飞行。验收期间不发送输入，不改系统散热策略。
- 每个场景单独记录 120 秒，预先选定时间段。相邻成功呈现间隔由长至短取前 `ceil(N/4)` 个，用这些间隔的数量除以其总秒数。每个场景都需达到 36 FPS。另列平均、P75 帧时间、1% low、最长间隔和缺失请求数。详细依据见[计时与对照设计](WINDOW_PERF_RESEARCH.md)。
- 整体启动耗时要求 PICO 不超过 Linux 主机 Steam Proton 的 2 倍。起点为本次游戏进程创建，终点为有地球背景、菜单按钮且前台窗口响应。两端从已登录、已有缓存、无异常退出对话框的状态开始，能确认 Start 时立即点击。分别记录总用时、可确认的人工等待、构建差异和观测误差。挂载单项只能用于定位差距，不能代替总启动时间。挂起、系统回收、只看到 Start 或缺少主机数据都不能判为达标。

## 执行

从已配置[窗口文件页共享和只读缓存映射的实验容器](PHASE1.md#wine-arm64ec-的-fex-文件映射)开始，先安装映射版 FEX 并生成 StratosView。设置 `ANDROID_SERIAL` 指向选定的 PICO，先关闭游戏并等待 Steam 退出同步，确保容器空闲。

```bash
./scripts/build-window-media.sh
./scripts/build-window-media-probe.sh
./scripts/build-window-present.sh
./scripts/build-gst-stratos.sh
./scripts/build-gst-audio-only.sh
./tests/test-window-media.sh
python3 -B -m unittest discover -s tests
python3 -B scripts/window_1080.py install
python3 -B scripts/window_1080.py probe
# 等探针退出，关闭该空闲 Wine 会话后再启动
python3 -B scripts/window_1080.py launch
```

安装会核对原版本，备份两份库和 UserCfg.opt 到容器的 `.window-1080`，保留原有快捷方式。通过 launch 创建独立硬解配置并复查音视频工厂。启动后等待创建游戏进程，按 [运行状态](PHASE1.md#运行状态)记录本轮数据。进入正常模式和菜单后，用 `scripts/live-probe.sh window` 核对 Wine PID、焦点、尺寸与响应。Android PID 与 Wine 的 PID 不通用。选当前游戏主窗口的 CSV 文件名，确认每段开始和结束时的画面，切换场景后再运行下一行。

```bash
python3 -B scripts/window_capture.py "$android_pid" "$csv_name" main-menu
python3 -B scripts/window_capture.py "$android_pid" "$csv_name" free-flight-map
```

采样器以同一呈现时钟在最近一次写出的记录之后预留 4 秒，再测 120 秒。它按约 5 秒间隔核对前台调度组、进程启动时间、设备号和文件编号。采样前后核对游戏配置及前台窗口。两个边界也会核对游戏进程中的高通硬解证据、插件文件、GStreamer 注册表、音频专用插件和解码输出记录。游戏进程创建后应先核实启动视频确实由硬件输出。硬件组件创建成功但未产出画面、软件视频工厂可见、证据缺失或被替换，均不通过。具体见[设备端验证](../tools/media/gst-stratos.md)。场景与机型由操作员看图确认，脚本不能辨别地图和主菜单。保留原始 CSV 和参数摘要在本机 `build/benchmarks`，仓库只记录统计。不外传账号、截图、缓存或游戏文件。采集中断记为未验证，保留失败原因，不能从长录制里回选最快的两分钟。

每轮比较同一场景、画质与缓存状态。若同时改动多个组件，结果只作整体基线。切换候选后重测，记录慢帧改善与回归。若达不到目标，依据同一场景的调度、换页、GPU 活跃时间及呈现等待选择下一项改动。

可选的窗口资源诊断用 `./scripts/build-pico.sh --window-present --offline` 单独构建到 `build/wxr-present`，默认构建不含这两个补丁。仅构建不会改动真机。替换 APK 后须重新验证环境中引用的 Android 原生库路径。

回退前退出空闲容器。先执行 `python3 -B scripts/window_1080.py restore`，需要时再执行 `python3 -B scripts/window_fex.py restore`。本机保持对应版本的实验 DLL 以核对回退前的 SHA-256。

## 启动对照

两端顺序运行，等上一端游戏退出和 Steam 同步完成。主机保留用户配置并单独注明分辨率及画质。使用相同的 `-FastLaunch` 参数。以下命令只读进程，创建各自本机时钟域的记录。每次重新启动使用新文件名。只有已有缓存的运行才用 `warm`。

```sh
mkdir -p build/benchmarks
python3 -B scripts/host_boot.py --cache-state warm --record build/benchmarks/host-1.json
python3 -B scripts/pico_boot.py --pid "$android_pid" --expect-build 27379955 \
  --cache-state warm --record build/benchmarks/pico-1.json
```

每个事件用本端的单调时间括住。在主机上用 `python3 -B scripts/host_boot.py --pid "$linux_pid"` 的 `observed_ns`。在头显上用 `python3 -B scripts/pico_boot.py --clock` 的 `observed`。操作前取最早值，确认后取最晚值。复核 PID 和创建 tick 未发生变化。同一轮只使用同一台设备的时钟。

将首次菜单就绪的区间填入相应 JSON 的 `menu_ready`。其中 `earliest_ns` 取最后一次确定尚未就绪的观察前界或进入菜单所必需的点击前界，`latest_ns` 取画面和响应均核实后的上界。只观测到加载中时保留 `null`。若没有人工等待则填写 `"manual_waits": []`，等待时间不明时保留 `null`。若有等待，每项为带 `start`、`end` 的对象，字段各用一对 `earliest_ns` 和 `latest_ns`。账号切换、重新授权、异常提示和挂起单独记录，不拿来放宽主机限时。

```sh
python3 -B scripts/boot_compare.py build/benchmarks/host-1.json build/benchmarks/pico-1.json
```

只有头显总用时上界不超过主机总用时下界的两倍才通过。两个区间跨过阈值或缺少就绪证据时，结果为 `unverified`。扣除人工等待的比值只用于诊断。详见[设备记录](../perfetto_analysis_report.md#原生-1080p-普通窗口)和[解码开销对照](WINDOW_MEDIA.md)。

## FEX 元数据池的回收对照

在同一份 `view` 文件缓存、相同 TSO 和画质下比较[块链接页释放补丁](../patches/fex/block-links-lifetime.patch)。只在空闲的独立调试容器操作。基线使用相同参数，省去两处 `--fex-lifetime`。保留前一轮图形日志和测量结果。

```sh
bash tests/test-fex-lifetime.sh
bash scripts/build-window-fex.sh lifetime
python3 -B scripts/window_fex.py install-lifetime
python3 -B scripts/window_1080.py install --pace --wsi --fex-lifetime
python3 -B scripts/window_1080.py launch --pace --wsi --fex-lifetime --gpu-color --memory-trace --conversion-meta
```

独立输出使用 `build/fibers/lifetime-current`，不切换 view-current。切换前会校验原库备份、view 和候选的 SHA-256。重建产生的不同散列必须先复核源码、工具链和 PE 标记，不能跳过校验。启动前后记录实际库散列，主动终止、设备内存回收和图形超时均保留为失败样本。计时和画质口径不变。游戏退出、云同步结束并正常关闭 Steam 和 Wine 后，用 `python3 -B scripts/window_fex.py restore-view` 回到基线。原有的 `restore` 用于回到最早保存的原库。

## 已登录测试副本的托盘启动对照

仅用于已获临时网页组件测试许可、且已在独立副本中登录的现有 Steam 客户端。仓库不提供客户端或登录数据。执行 `bash scripts/build-window-tray.sh` 后，可在上面的 `launch` 命令加一次 `--steam-tray`。这个选项把当次入口中的可执行文件及对应的窗口类指向独立的 [StratosTray](../tools/probes/window-tray.c)，保留基线入口和原始启动器。省略该选项即可还原下一轮启动方式。

[Steam 的启动参数说明](https://help.steampowered.com/en/faqs/view/0188-6bb7-d467-08e1)中，`-silent` 将主窗口收至托盘。网页辅助进程仍可能存在。托盘版不主动打开库页面，沿用原入口约 50 秒的首次等待，再通过现有 Steam 客户端请求一次启动。只在本人授权的独立测试环境使用，并保持正常的登录、许可、云同步和退出流程。记录进程数量、匿名驻留量与换出量，按相同 VFS 阶段和图形堆使用量比较。

## FEX 调度候选

`scripts/build-window-fex.sh view-tuned` 从同一份只读缓存映射补丁构建独立 DLL。与 `view` 一样用 Release、通用 ISA 和默认的非 LTO 链接。仅在编译模拟器 C/C++ 时加 `-mtune=oryon-1`，不指定新的指令集。用 LLVM-MinGW 23.1.2 编译后两个文件均包含 Wine 标记，25 个导出名和序号相同。测试过的 ARM64EC ThinLTO 构建在链接时缺少带前缀的 EC 符号，未部署。

仅在已退出游戏、Steam 和 Wine 的独立调试容器中，先用 `scripts/window_fex.py restore` 恢复有校验记录的原始 DLL，再用 `scripts/window_fex.py install-tuned` 选择候选。单独运行[整数栅格化探针](../tools/probes/geometry-probe.md)，然后退出探针会话，执行 `restore` 和 `install-view` 回到正式测量版。调试容器的游戏启动器仍要求完全匹配已验证的 view 文件。微基准不能代替真实游戏帧率和启动记录。

## 诊断交换链等待

在成功呈现和无输入状态观测均有效时，用下列命令在同一轮实测中比较最后一次输入后第 60 秒前后的表现。三个 CSV 及场景资料必须来自同个进程和交换链。先用 `window_idle.py` 核对传入探针的 Wine PID、退出状态、时间范围和桌面状态。每个角色只计完全落在同一时段内且已写完的计时桶。跨界桶、焦点中断和年龄阈值两侧观测之间的空白都不插值。应用、队列和等待线程可能并行。此分析只用于定位耗时，验收仍使用完整 120 秒成功呈现间隔。

```sh
python3 -B scripts/window_wsi_segments.py "$wsi" --idle "$idle" --age-ms 60000 \
    --scene-json "$menu/scene.json" --scene-json "$map/scene.json"
```

当 Perfetto 显示主线程由 vkd3d_queue 唤醒，且该线程又由 WSI 唤醒时，使用单独的[计时补丁](../patches/vkd3d-proton/window-wsi.patch)。先按前文构建常规测量版，再执行以下操作。各次安装前都需确保私有 Wine 会话已正常退出。

```sh
./scripts/build-window-wsi.sh
python3 -B scripts/window_1080.py install --wsi
python3 -B scripts/window_1080.py launch --wsi
```

用 `--control` 替换上面两处 `--wsi` 可运行同一 DLL 但不开额外计时。两处都不带参数时恢复原始呈现测量版。启动前校验实验 DLL 摘要。常规恢复命令仍可还原原始库和配置。所有路径保留高通硬解预检。

在 `C:\stratos-xr` 中按相同 Wine PID、链号和创建 tick 配对 `window-present-*.csv` 与 `window-wsi-*.csv`。前者仍是唯一的帧率数据源。后者按应用、队列、等待线程分别写入约一秒的计数、总纳秒和峰值。在同一角色内用该项总耗时除以实际调用数。各线程可能同时等待，不把跨线程时间相加。模式计数代表 vkd3d 请求，实际生效模式还需核对下层驱动或包装库。默认不开 GPU blit 时间戳采样。

同一计时 DLL 可单独试验 Winlator 的 Normal 同步策略。安装继续用 `install --wsi`，只在启动命令后追加 `--sync-normal`。该选项要求容器原本为 Turnip 且 frameSync=Never，复制现有图形驱动配置，仅在该轮生成的硬解快捷方式中切换 frameSync。缺失字段、重复选项或已有同名覆盖时拒绝启动。下一次省略选项即可继续使用原策略。验证时检查实际进程中的 WRAPPER_DISABLE_PRESENT_WAIT、MESA_VK_WSI_PRESENT_MODE 和设备创建日志，确认扩展确实可用。

使用 `python3 -B scripts/window_wsi.py "$wsi_csv" "$start_ns" "$end_ns"` 汇总完整落入取样区间的记录。起止值用同一交换链的 Wine QPC 纳秒。各线程分开统计，跨界和关闭时写出的 partial 行不计入均值。用 [D3D12 清屏探针](../tools/probes/wsi-present.md) 单独核对图像回收与同步路径，不能代替真实游戏测量。

### 图像数量与最终复制

单独的 `launch --turnip-profiled` 在本次临时启动入口设置 `TU_AUTOTUNE_ALGO=profiled`。[Mesa 的 Turnip 文档](https://docs.mesa3d.org/drivers/freedreno.html#autotune)说明该算法依据渲染通道实测时间在 GMEM 和系统内存之间选择，可能加大帧时波动。启用前检查具体驱动支持此选项、没有其他渲染模式覆盖。保留相同分辨率、渲染比例和硬解器，比较 GPU 工作周期和最慢四分之一原生帧。进程中存在该变量不能单独证明算法已参与选择。省略参数即回到原设置。

`launch --turnip-prefer-sysmem` 只给本次临时快捷方式增加 `TU_AUTOTUNE_ALGO=prefer_sysmem`。V37 发布包中的驱动与项目留存 ELF 的 SHA-256 均以 `b6d445f5` 开头，自报的 Mesa 基底 `a995eaeda4` 明确解析此值。它让符合条件的渲染通道优先使用系统内存，并为部分通道保留 GMEM。KGSL 创建上下文时仍设置原有 GMEM 标志，因此该选项不能保证消除 `kgsl:restore gmem timeout`。该实验与 `--turnip-profiled`、`--gpu-queue`、`--alloc-stats` 互斥。保持相同的 1080p 画质、硬解和 ROV 配置，比较开启与省略参数的两次独立启动，分别记录活动段和完整 120 秒的成功游戏帧间隔。[V37 发布](https://github.com/StevenMXZ/Adreno-Tools-Drivers/releases/tag/v37) · [算法解析](https://gitlab.freedesktop.org/mesa/mesa/-/blob/a995eaeda4339adb0278b06dcc98136011feac36/src/freedreno/vulkan/tu_autotune.cc#L285) · [KGSL 上下文创建](https://gitlab.freedesktop.org/mesa/mesa/-/blob/a995eaeda4339adb0278b06dcc98136011feac36/src/freedreno/vulkan/tu_knl_kgsl.cc#L50)

`launch --four-images` 只给本轮设置 `VKD3D_SWAPCHAIN_IMAGES=4`。从 vkd3d 本轮创建日志确认实际图像数、游戏分辨率和 DXGI BufferCount。切换这个参数时保持上次测量的 VSync 和窗口设置。可能增加显存、在途帧数和输入延迟，即使取图等待变短仍应复测真实帧间隔。

另一次独立诊断可用 `launch --wsi --blit-timing`。保留所用诊断库和其余硬件视频选项，默认关闭此项。每 31 个请求采样一次，在原有图像槽复用点读取 GPU 时间戳，不另等 GPU 完成。需确认本轮日志已截断重建、只有一条受测交换链、相应呈现文件及 WSI 文件的进程号、链号和创建 tick 一致。存在多个来源时停止归因。GPU 日志本身仅包含请求号和时长。以下命令中 `stream` 为已经独立验证的三段编号。仅导出匹配的行。

```sh
grep -oE 'Window blit request [0-9]+: [0-9]+ GPU ns\.' "$private_log" > "$blit_log"
python3 -B scripts/window_blit.py "$blit_log" "window-wsi-$stream.csv" \
    --blit-source "$stream" --scene-json "$menu/scene.json" --scene-json "$map/scene.json"
```

保留每个场景的原始 Present CSV 和摘要。只统计同一完整队列时间桶内具有成功呈现的请求，单列缺失及边界覆盖。最终复制的采样时长不代表整帧 GPU 时长。

## 窗口加载期间的内存压力

可在游戏进程创建后另开终端记录系统计数。每次使用独立日志，并与同轮启动记录配对。采样器在进程退出时结束。设备或连接中断时保留已写出的数据。

```sh
adb shell -T sh -s "$android_pid" < tools/android/watch-window-pressure.sh > build/benchmarks/pressure-1.log
python3 -B scripts/window_pressure.py build/benchmarks/pressure-1.log \
  --boot-record build/benchmarks/pico-1.json --start 165 --end 280
```

时间默认用启动记录中的进程年龄，单位为秒。若只提供压力日志，用设备启动以来的秒数。可用 `--watch` 加入同轮 watch-boot.sh 的进程内存上下文，该日志只粗略对时。不把其他进程的内存计入游戏。系统计数覆盖整台设备，包括图形服务和其他应用。保留原始计数单位，内存读数用 KiB，不能将不同计数相加当作本次游戏独占的回收量。输出单列缺失、计数重置、超过 2.5 秒的采样间隙和不完整末行。观察到采样低谷不能证明发生杀进程，需结合 lmkd 事件核对。

需要查找图形内存台阶时，在 `scripts/window_1080.py launch` 上加 `--memory-trace`，并在上述采样命令的 PID 之后加 `--budget`。仅对已有私有日志路径和 `no_upload_hvv` 配置生效。新选项只给当次快捷方式追加 vkd3d 自带的 `log_memory_budget`。启动前备份上轮日志。记录时使用 ADB shell 的身份读系统计数，应用身份只核对启动参数和私有日志文件的 inode、字节数。日志截断或更换时另分段，不能把旧日志长度当成当次分配。按文件已写入的行尾偏移与设备采样时刻近似对齐。日志写入有缓冲，还有额外的堆预算查询与磁盘开销。该模式用于归因，正式计时应关闭。
