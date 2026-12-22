# 平面窗口启动时的 H.264 解码开销

2026-12-22。窗口启动只允许高通硬件解码。按[游戏进程中的验证步骤](../tools/media/gst-stratos.md#在独立调试容器验证)核查独立插件、注册表、厂商组件和实际输出。任一项失败即终止验证，不能回退到软件视频解码。音频采用独立的[纯音频插件](../tools/media/audio-only/README.md)。已解码帧的复制、色彩转换、上传仍需单独测量。

[硬件解码运行记录](../perfetto_analysis_report.md#真实-4k-硬解后的-cpu-色彩转换)显示，解码器之后的两级 NV12 透传和其他线程池中的颜色转换可以同时发生。比较候选路径时必须保持源尺寸、时间戳、色彩范围、矩阵、色度位置与过滤精度。不能用播放器单独运行的倍速作为整个游戏的启动收益。

## 软件解码时期的历史对照

下面只分析以前保留的记录。此前的线程上限方案已停止测试，不适用于当前启动器。

[启动记录](../perfetto_analysis_report.md)中，使用 FEX 文件映射的一轮大型资源挂载耗时 466.965 秒。按采样边界估计，主线程运行约 238.5 秒，可运行但等调度约 146 秒。Linux 主机同组挂载用时 40.163 秒。即使完全消除这 146 秒等待，主线程运行时间仍超过同组参考值的两倍。**完整启动目标**应单独在两端按游戏进程创建至主菜单可交互计时，记录游戏版本、网络、缓存冷热和是否有人工提示。不能用挂载组时长替代完整启动时间。

### 对照已有调度轨迹

下表使用 Perfetto v59.1 和 [decoder.sql](../tools/xr/decoder.sql)。轨迹来自 1280×720 平面加载阶段，每行都是不同启动的片段，不可外推到 1080p 主菜单或自由飞行地图。单位为毫秒。

| 本机轨迹 | 调度跨度 | H.264 线程 CPU 合计 | 主线程运行 | 主线程等调度 | 等调度与解码重叠 | 名称含 Steam 的线程 CPU 合计 | kswapd0 运行 |
|---|---:|---:|---:|---:|---:|---:|---:|
| warm-pressure | 5962.4 | 2407.7 | 2174.2 | 2763.5 | 1092.6 | 218.9 | 1669.6 |
| continue-pressure | 5953.0 | 6222.8 | 3306.8 | 2041.9 | 1492.4 | 275.2 | 57.4 |
| view-pressure | 5978.3 | 4713.4 | 2743.6 | 1473.4 | 959.8 | 292.3 | 51.8 |

| 本机轨迹 | 有调度记录的解码线程数 | 同时运行 1 个 | 同时运行 2 个 | 同时运行 3 个 |
|---|---:|---:|---:|---:|
| warm-pressure | 8 | 2379.8 | 14.0 | 0.0 |
| continue-pressure | 8 | 3176.2 | 1507.0 | 10.9 |
| view-pressure | 8 | 3343.9 | 676.8 | 5.3 |

```bash
for trace in build/window/{warm,continue,view}-pressure.pftrace; do
    echo "$trace"
    trace_processor query "$trace" -f tools/xr/decoder.sql
done
```

查询只计已闭合的调度片段，取运行时间最长的 `ACE: WinMain*` 线程。等调度包含 `R` 和 `R+`，不含睡眠和锁等待。对所有 CPU 的 `av:h264:*` 运行区间按起止时间求并集，多个解码线程同时运行时，重叠时间只计一次。CPU 合计允许超过墙钟跨度。重叠不代表解码抢占了主线程，也不能折算成可节省的启动时间。缺少调度数据时 `sched_ms` 为空。

这批轨迹缺少可靠的进程关联。解码和 Steam 标签覆盖全系统，可能混入其他程序，也可能漏掉使用通用线程名的 CEF 工作线程。保持隔离容器内的[只读文件页共享](PHASE1.md#独立窗口容器的文件页共享)和原有沙箱。现有数据不足以支持挂起后台进程、更改进程亲和性或降低登录与云同步线程的优先级。下一轮在相同加载阶段、主菜单和自由飞行地图各取短片段，补充进程与线程关系，并对照 [pressure.sql](../tools/xr/pressure.sql) 中的换页和唤醒关系。先确认视频线程是否仍在工作。

### 原镜像的限制

- Proton Wine 固定版本 `957ac7cfa4f533fe995b3cccdddf9646b25f16f0`。在 `dlls/winegstreamer/unixlib.c` 中，初始化读取进程亲和掩码，`set_max_threads` 对支持 `max-threads` 的 `avdec_*` 元素设置上限。64 位路径最多取 16，查询失败传 0 由解码器自动选择。调用点包括 `wg_parser.c` 的 `deep_element_added_cb` 和 `wg_transform.c` 的 `transform_create_decoder_elements`。未发现控制这个上限的现成 Wine 环境变量。
- Dawn 42 镜像的 `libavcodec.so.61.19.101` 编译参数包含 `--disable-mediacodec --disable-jni --disable-vulkan --enable-neon`。GStreamer 插件目录有 libav 和 OpenH264，未发现 Android Media 插件。调整插件排名不能让这份 FFmpeg 启用硬解。引入 Android 硬解还需验证同步、色彩空间、像素格式、寻址和帧时间戳。
- [PE 构建](../scripts/build-arm64ec.sh)配置了 `--without-gstreamer`。解码线程选择在 Bionic 侧。预装 `lib/wine/aarch64-unix/winegstreamer.so` 是 Android API 28 的 ARM64 ELF，依赖 `ntdll.so` 和 10 个 GStreamer、GLib 相关库。原生和 WoW64 调用表各 296 字节，均与源码的 37 个槽位数相符。槽位数相同无法证明各项结构布局和调用顺序一致。
- 镜像中的 GStreamer 1.26.1、GLib 2.84.0 仅附运行库，未附 Android 开发头文件。本机 Linux 头文件来自 GStreamer 1.28.10、GLib 2.90.2。当前单独构建 GStreamer 插件，无需替换 Unixlib。[媒体关闭补丁](../tests/window-media.md)仅涉及 PE 的会话销毁顺序。

## Bionic 堆取样

```sh
bash scripts/build-gst-stratos.sh --heap-sample
bash tests/test-window-heap-sample.sh
```

[插件补丁](../patches/gstreamer/stratos-heap-sample.patch)仅应用于独立目录 `build/gst-stratos-heap`。沿用硬件 AVC 和转换元数据。建立专用注册表时校验插件摘要，保持原始硬解输出格式。只在本次配置提供 `STRATOS_HEAP_SAMPLE=1`、Bionic 程序名匹配游戏且新增至少 600 个已交付帧后，利用原有统计时机取一次进程内的 `mallinfo`，进程内各实例至少间隔五秒。查询位于当前帧交付后、解码器下一次工作前，记录调用耗时；不会主动释放或调整堆。宿主测试使用合成的帧队列、时钟和堆数字，未解码视频。

同一日志中的 `heap-sample 1` 后面依次为累计交付帧、单调时钟微秒、查询耗时微秒、arena、hblkhd、uordblks、fordblks、keepcost。后五列为 Bionic 报告的字节值。空闲块不保证处于可立即归还的物理页内。计数范围不含其他进程的堆；也不能完整覆盖 Wine 的虚拟分配、FEX 工作区、GPU 以及硬解组件的缓冲。程序名不匹配、视频播放结束或帧处理停顿时可能没有记录，缺失不作零值。应与同次运行的 [VMA 分组](WINDOW_VMA_GROUPS.md)对照。

启动实机候选时，在原先已核验的普通窗口 launch 参数中同时指定 `--heap-sample --gpu-color --conversion-meta`。不需要对基线 DLL 更改安装参数。省略 `--heap-sample` 即可在下一启动使用原插件。独立构建 SHA-256 为 `6363f27a00ca776d82c9d9fdc1a6d939a477fabb3a22fc5c1898279137cdc5c0`。取样版仅作内存诊断，测帧率仍使用常规硬件配置。
