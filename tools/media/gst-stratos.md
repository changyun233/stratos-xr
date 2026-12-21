# Wine MF 的私有 H.264 硬件解码插件

`stratosh264dec` 接收 `video/x-h264,stream-format=byte-stream,alignment=au`，将完整访问单元提交到 Stratos MediaCodec 核心。核心以名称创建 Qualcomm AVC 硬件组件并核对返回名称。打不开组件、输出格式未知、时间戳无法关联或排空超时会导致解码错误。插件使用 Qualcomm 解码后的 I420 / NV12 数据，按裁剪后尺寸和各平面步长复制至 GStreamer 协商的缓冲区。输出保留输入的像素宽高比和帧率，并应用组件报告的色彩范围、矩阵、原色与传递函数。[GstVideoDecoder](https://gstreamer.freedesktop.org/documentation/video/gstvideodecoder.html) · [Android NDK MediaCodec](https://developer.android.com/ndk/reference/group/media)

固定 Wine 在 `wg_transform.c` 中用已解析的压缩 caps 和 `video/x-raw` 匹配解码器。它可插入 `h264parse`、`winegstreamerstepper` 和下游 `videoconvert`。插件仅接受 Annex B AU，使解析器在 AVC/AVCC 输入时协商转换。输出按 MediaCodec 返回的时间戳找回对应的 GstVideoCodecFrame，并保留该帧原始纳秒 PTS、duration 和 Wine 的参考时间戳元数据。GStreamer EOS 调用同步排空，flush 丢弃尚未交付的旧帧。[Wine 选择工厂](../../external/Proton/wine/dlls/winegstreamer/unixlib.c#L96) · [Wine 管线构建](../../external/Proton/wine/dlls/winegstreamer/wg_transform.c#L617)

## 构建与主机验证

~~~sh
scripts/build-gst-stratos.sh
scripts/build-gst-audio-only.sh
scripts/build-gst-stratos-test.sh --parser
~~~

第一条使用 NDK 27、Android API 28 和镜像中的真实 AArch64 Bionic 汇入库。镜像中的 GStreamer 为 1.26.1、GLib 为 2.84.1，未附开发头。默认使用缓存的上游 GStreamer 1.26.10 / GLib 2.80.3 公共 LP64 小端头。也可用 `GST_ANDROID_SDK_ROOT` 指定 1.26 系列 Android SDK。链接强制解析所有引用，导出 `gst_plugin_stratos_get_desc`、`gst_plugin_stratos_register`。候选位于 `build/gst-stratos/`，没有安装至镜像。

主机测试使用真实 GStreamer 基类、动态插件注册器及模拟硬件输出。用三帧乱序提交验证 nanosecond PTS、参考元数据、奇数裁剪尺寸、填充步长、颜色范围、EOS 及硬件创建失败。可选的 `--parser` 使用已经生成的公开 720p H.264 夹具，实际 `h264parse` 向模拟硬件插件交付 72 帧。它还用合成正弦音生成 WMAv2，验证附加音频配置能通过 `decodebin` 输出非空 PCM。主机测试不执行软件视频解码，也不能验证设备硬件像素输出。设备回报的非零原点裁剪超出已暴露像素平面时，当前核心会显式拒绝该帧。模拟硬件的 720p 解析测试仅验证压缩数据流协商。

## 可选的下游转换诊断

~~~sh
scripts/build-gst-stratos.sh --conversion-trace
tests/test-gst-conversion.sh
tests/test-gst-conversion.sh --leaks
~~~

诊断构建固定写入 `build/gst-stratos-review/profile/libgststratos.so`，忽略 `GST_STRATOS_BUILD`，仅生成严格视频配置。普通构建不编译探针。诊断版仍要求高通硬解，沿用 `GST_DEBUG=stratoscodec:4`。独立验证时应核对新插件的实际 SHA-256，并保留原有音频专用模块、注册表隔离和硬解准入检查。主机测试仅用模拟输出队列，`--leaks` 只在主机检查退出时遗留的 GStreamer 对象。两轮各 7005 帧的测试还检查了 EOS、积压帧刷新与停止时的解码器释放。

每次现有 `hardware-output` 统计后，探针沿当前解码器的同步连接查找前两处 `videoconvert`。各自下一次推送原始帧时记录一条 `raw-conversion`，包含链中次序、两端固定格式、尺寸、颜色和基类透传状态。未知枚举记为 `other`，缺失颜色记为 `absent`，Wine 设置的 `0:0:0:0` 记为 `unset`。新增消息不写对象名称、原始 caps、来源或帧内容。

`passthrough=0` 且格式变化表示该次推送实际经过格式转换。`passthrough=1` 只说明该点透传。`stage=unobserved` 表示在限定路径内没有找到转换器。探针不跨队列、分支或独立的后续 MFT，也不会在无后续推送时报告。不能据此断定其他处理阶段的 CPU 占用或关联并发视频。

## 独立转换器的协商信息

~~~sh
scripts/build-gst-stratos.sh --conversion-meta
tests/test-gst-meta.sh
tests/test-gst-meta.sh --leaks
~~~

`--conversion-meta` 和 `--conversion-trace` 是互斥的独立构建。前者固定输出 `build/gst-stratos-meta/profile/libgststratos.so`，保留原有高通硬解和 `hardware-output` 统计。沿用 `GST_DEBUG=stratoscodec:4`。只在插件加载时已开启该级别的进程内观察后续加入 GstBin 的 `videoconvert` 和 `videoconvertscale`，可覆盖与解码器不直接相连的管线。每次输入或输出 CAPS 协商后，首次输出才记录一条 `converter-meta`。首次输出前的重复协商合并为一次，记录最终状态。观察器不读取缓冲区、时间戳、对象名、文件路径或原始 caps。插件对象销毁时移除监听和未触发的探针。

在独立调试容器中运行时，给 `scripts/window_1080.py launch` 和对应的 `scripts/window_capture.py` 都加上 `--conversion-meta`。两者会核对指定的构建，硬件视频和纯音频注册表校验照常执行。下一轮省略该参数可恢复常规硬件插件。

下列为主机原始图像测试的消息示例。GStreamer 自带的日志前缀省略。

~~~text
converter-meta in=NV12 size_in=3840x2160 site_in=2 color_in=2,3,5,1 out=BGRA size_out=3840x2160 site_out=0 color_out=1,1,5,1 passthrough=0 config=0 threads=8 cpus=20
~~~

两端信息来自 GstVideoFilter 解析后的输入和输出。色度位置采用 GstVideoChromaSite，0 表示未知，1 表示 JPEG，2 表示 MPEG-2 水平共址，6 表示水平和垂直共址。颜色四元组依次为范围、矩阵、传递函数和原色。例如 `2,3,5,1` 表示限幅 BT.709。格式只输出白名单值或 `other`。枚举超界和大于 254 的计数记为 255。

`threads` 表示配置请求数，0 表示自动选择。`config=1` 表示存在优先于元素属性的 converter-config，此时使用其中的线程选项，未指定则取 1。`cpus` 是 GLib 报告的可用处理器数。实际参与的线程还受转换器分块、任务池和透传状态影响。单独修改配置且无后续 CAPS 时不会产生新记录。启动前已建好的元素、未加入 GstBin 的元素、直接调用 GstVideoConverter 的代码也不可见。多路同配置视频无法只靠这些字段区分。

主机测试覆盖独立原始管线、插件冷加载与缓存加载、颜色与色度配置、重复协商、敏感字段过滤、并发建拆管线及转换器比观察者存活更久的情况。`--leaks` 仅在主机的模拟生命周期测试中启用 GStreamer 对象检查。

## 独立进程

把 `profile/` 的模块和 `gst-stratos-run.sh` 放入独立实验目录。提供可写私有临时目录，保留该 Wine 进程原来的库搜索路径。对自行管理 Binder 的 Android 应用进程，应沿用其 Binder 生命周期。独立 Wine 命令行进程可显式设置 `STRATOS_CODEC_BINDER=1`。下面的参数为占位路径。

~~~sh
GST_DEBUG_NO_COLOR=1 GST_DEBUG=stratoscodec:4 STRATOS_CODEC_BINDER=1 \
  sh /private/gst-stratos-run.sh /private/profile /private/tmp /private/wine64 Probe.exe
~~~

脚本每次创建空的私有注册表，只在私有目录链接 11 个白名单模块，关闭两个版本的系统插件搜索路径。该配置含 MF 请求的 `capssetter`、`deinterlace` 和 `videoflip`。明确组件名的 `hardware-open` 证明实例成功创建，首帧和之后每秒的 `hardware-output` 记录硬件输出交给 GStreamer 的帧数、尺寸、格式和颜色，`hardware-eos` 给出最后的累计值。源读取器成功返回对应的 NV12 样本并到达 EOS，才能验证端到端交付。

## 保留 WMA 和 AAC 的自动选择实验

`audio-profile/` 同时包含镜像自带的 libav 音频和视频工厂、ASF 解复用，以及音频解析、重采样和转换模块。对于 Wine 的按排名自动选择路径，使用审计启动器。

~~~sh
GST_DEBUG_NO_COLOR=1 GST_DEBUG=stratoscodec:4 STRATOS_CODEC_BINDER=1 \
  sh /private/gst-stratos-run.sh --audio /private/gst-stratos-ranks \
  /private/audio-profile /private/tmp /private/wine64 Probe.exe
~~~

审计程序先枚举这个镜像实际注册的工厂，为所有非纯音频的解码器生成零排名，仅放行 `stratosh264dec`。第二个全新进程加载相同配置，复现 Wine 的 `GST_RANK_MARGINAL`、H.264 sink 和 raw video src 筛选，要求仅有 Stratos，并检查 WMA 1/2/Pro 及 AAC 工厂均可选。检查失败即终止启动。主机测试的具体结果是保留 96 个可自动选择的音频工厂、排除 115 个解码工厂，并成功输出 WMAv2 PCM。设备厂商镜像应由自身的审计程序给出计数。

这个保证限于按排名自动选择的路径。显式按名字直接建立元素可以调用零排名工厂。若需要连显式创建也无法使用软件 AVC，可使用上面的严格视频 profile。正式游戏启动使用[音频专用库及强制预检](audio-only/README.md)，不采用上述排名方案。上游音频和视频编解码器有独立注册函数。[gst-libav 注册入口](https://sources.debian.org/src/gst-libav1.0/1.26.2-1%2Bdeb13u1/ext/libav/gstav.c/)

## 在独立调试容器验证

`scripts/window_1080.py launch` 使用单独的插件目录、空的系统搜索路径和独立注册表。媒体进程通过显式环境变量启用 Binder 监听。保留 Android 系统和共享 Wine 镜像。NDK 核心仅接受厂商组件 `c2.qti.avc.decoder`。GStreamer 接收主机可读的 YUV 缓冲区，会按步长复制，有后续颜色转换的可能。

先在 Linux 编译。测试素材来自合成图案。参考 CRC 由 Linux 单独计算，播放端无软件视频解码回退。

~~~sh
scripts/test-hwcodec.sh
tests/test-stratos-codec.sh --ndk
python3 tools/media/test-hwcodec-host.py
scripts/build-mf-source.sh
~~~

可将 `build/hwcodec-test` 的测试 ELF、`1080p.fixture`、`1080p.h264` 放入头显 shell 私有测试目录，执行 `./stratos-hwcodec-test 1080p.fixture 1080p.h264`。逐帧校验、跳转测试和吞吐量分开。720p 特殊样片测试非零原点裁切，设备报告的原始裁切超出输出内存边界时核心会拒绝。仅在已经启动的空闲测试 Wine 中执行 `scripts/test-mf-source.sh`，使用独立合成 MP4，检查 NV12、60 个样本、时间间隔、硬件输出、硬件 EOS 和关闭。完整游戏运行时不要同时运行此探针。

游戏启动后核对 `scripts/window_codec_evidence.py` 的 `collect_codec_evidence` 结果。游戏原生进程的硬件视频输出尺寸由视频源决定。窗口分辨率和游戏渲染精度由图形配置与逐帧记录另行核对。调试文本只保留在应用私有目录，仓库记录摘要。

要在游戏里定位后续颜色转换，先使用 `scripts/build-gst-stratos.sh --conversion-trace` 单独构建诊断插件。在 `scripts/window_1080.py launch` 和对应的 `scripts/window_capture.py` 命令上都加 `--conversion-trace`，使预检、实际加载、测量前后均匹配同一诊断插件。常规运行省略此项。核对 GStreamer 日志中的 raw-conversion 行时，透传结论只适用于已观测的两个节点，后续独立转换器仍可能消耗 CPU。查阅[合成 4K 输出格式对照](mf4k/README.md)可分别测量交付 NV12 和 I420 所需的时间。
