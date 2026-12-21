# 平面窗口启动时的 H.264 解码开销

2026-12-22。现有数据支持将解码线程上限作为次要实验。**保留当前解码器和默认并发**。三个加载片段中都能看到 8 个 H.264 线程，同时运行 3 个线程的时间最多只有 10.9 ms。把线程池缩到 3 个可能减少缓冲区或唤醒开销，能否缩短加载还需实测。

[启动记录](../perfetto_analysis_report.md)中，使用 FEX 文件映射的一轮大型资源挂载耗时 466.965 秒。按采样边界估计，主线程运行约 238.5 秒，可运行但等调度约 146 秒。Linux 主机同组挂载用时 40.163 秒。即使完全消除这 146 秒等待，主线程运行时间仍超过同组参考值的两倍。**完整启动目标**应单独在两端按游戏进程创建至主菜单可交互计时，记录游戏版本、网络、缓存冷热和是否有人工提示。不能用挂载组时长替代完整启动时间。

## 在现有调度轨迹上复测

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

## Wine 与 Android 镜像的限制

- Proton Wine 固定版本 `957ac7cfa4f533fe995b3cccdddf9646b25f16f0`。在 `dlls/winegstreamer/unixlib.c` 中，初始化读取进程亲和掩码，`set_max_threads` 对支持 `max-threads` 的 `avdec_*` 元素设置上限。64 位路径最多取 16，查询失败传 0 由解码器自动选择。调用点包括 `wg_parser.c` 的 `deep_element_added_cb` 和 `wg_transform.c` 的 `transform_create_decoder_elements`。未发现控制这个上限的现成 Wine 环境变量。
- Dawn 42 镜像的 `libavcodec.so.61.19.101` 编译参数包含 `--disable-mediacodec --disable-jni --disable-vulkan --enable-neon`。GStreamer 插件目录有 libav 和 OpenH264，未发现 Android Media 插件。调整插件排名不能让这份 FFmpeg 启用硬解。引入 Android 硬解还需验证同步、色彩空间、像素格式、寻址和帧时间戳。
- [PE 构建](../scripts/build-arm64ec.sh)配置了 `--without-gstreamer`。解码线程选择在 Bionic 侧。预装 `lib/wine/aarch64-unix/winegstreamer.so` 是 Android API 28 的 ARM64 ELF，依赖 `ntdll.so` 和 10 个 GStreamer、GLib 相关库。原生和 WoW64 调用表各 296 字节，均与源码的 37 个槽位数相符。槽位数相同无法证明各项结构布局和调用顺序一致。
- 镜像中的 GStreamer 1.26.1、GLib 2.84.0 仅附运行库，未附 Android 开发头文件。本机 Linux 头文件来自 GStreamer 1.28.10、GLib 2.90.2。缺少可验证的匹配构建链，因此本次没有替换 Unixlib，也没有加入启动开关。[媒体关闭补丁](../tests/window-media.md)仅涉及 PE 的会话销毁顺序。

如果取得匹配的 Android 开发包，可在独立副本的 `set_max_threads` 中增加显式试验条件。只对已核验为 `xuser-4` 的测试前缀、目标游戏进程和工厂名完全等于 `avdec_h264` 的元素生效。在原值非零时取原上限与 3 较小者，原值为 0 时试 3。关闭开关或身份无法确认应保留原逻辑。保持共享结构、调用表、解码格式、时间戳和视频播放策略不变。发布前应核对 Bionic 依赖与两个调用表，验证原库备份、恢复、音画同步、逐帧内容和解码漏帧，随后交替重复完整启动测量。

## 主机合成视频对照

本机 Linux x86-64 使用 FFmpeg n9.1 和 GStreamer 1.28.10，合成 6 秒 1920×1080、30 FPS 的 H.264 测试视频。1、2、3、8 个线程解出的 I420 字节流 SHA-256 均相同。实时播放顺序为 8、3、3、8。8 线程使用 1.08 和 1.10 CPU 秒，3 线程均为 1.05 CPU 秒，四次经过时间为 6.31–6.32 秒，峰值 RSS 为 205268–205808 KiB。该实验不经过 Wine、Android 或真实游戏，只能验证这个样本的解码内容一致，无法据此推断设备收益。

```bash
set -euo pipefail
mkdir -p build/mf
work=$(mktemp -d build/mf/decoder-XXXXXXXX)
ffmpeg -hide_banner -loglevel error -f lavfi -i testsrc2=size=1920x1080:rate=30 \
    -vframes 180 -c:v libx264 -preset veryfast -threads 4 -crf 19 -g 60 \
    -pix_fmt yuv420p -f h264 "$work/sample.h264"
for n in 8 3 2 1; do
    gst-launch-1.0 -q filesrc location="$work/sample.h264" ! h264parse ! \
        avdec_h264 max-threads="$n" ! video/x-raw,format=I420 ! \
        fdsink fd=1 sync=false | sha256sum
done
for n in 8 3 3 8; do
    /usr/bin/time -f "threads=$n user=%U sys=%S elapsed=%e RSS_KiB=%M" \
        gst-launch-1.0 -q filesrc location="$work/sample.h264" ! h264parse ! \
        avdec_h264 max-threads="$n" ! video/x-raw,format=I420 ! fakesink sync=true
done
```
