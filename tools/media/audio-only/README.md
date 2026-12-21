# 私有 GStreamer 音频解码插件

`libgststratosavaudio.so` 沿用上游 gst-libav 1.26.1 的音频解码实现、工厂名、caps、声道、时间戳及 drain 逻辑。唯一的插件注册入口调用 `gst_ffmpegauddec_register`，上游在遍历 FFmpeg codec 时要求 `AVMEDIA_TYPE_AUDIO` 和 `av_codec_is_decoder`。打开 codec 时再次核对这两个条件。Bionic 产物链接镜像原有的 libavcodec 61.19.101 和 libavutil 59.39.100。完整 FFmpeg 库可供镜像中其他进程照常使用。

~~~sh
scripts/build-gst-audio-only.sh
tools/media/audio-only/test-host.sh
~~~

构建缓存位于 `build/gst-audio-only/downloads/`，可用 `GST_AUDIO_SOURCE_CACHE` 指向已有缓存。构建脚本校验两个官方发布包的固定 SHA-256，从 FFmpeg 7.1.1 生成 Android 公共配置头，仅编译插件、上游音频解码和共用格式映射。NDK 27/API 28 的最终链接使用镜像的实际 Bionic 库。若本机没有脚本所列的缓存开发头，设置 `GST_ANDROID_SDK_ROOT` 指向 GStreamer 1.26 Android SDK。构建与设备配套的 H.264 硬件模块可通过 `GST_HARDWARE_PLUGIN` 指定。[GStreamer 1.26.1 源码](https://gstreamer.freedesktop.org/src/gst-libav/gst-libav-1.26.1.tar.xz) · [FFmpeg 7.1.1 源码](https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz)

将同一构建下的 `profile/`、`strict-check` 和 `run-strict.sh` 放进私有实验目录。启动脚本每次新建空注册表，只显式链接 16 个指定的模块。预检会逐个验证新插件的工厂都继承 GstAudioDecoder，实例化 WMA1/WMA2/WMAPro/AAC 和硬件 AVC 适配器，并要求显式按名字创建六种常见软件视频解码器均失败。预检不提交媒体数据。Wine 应继承这组环境；设备独立 Wine 进程的 Binder 设置由调用方决定。

~~~sh
sh /private/run-strict.sh /private/profile /private/strict-check /private/tmp /private/wine64 Probe.exe
~~~

主机对照使用相同的 FFmpeg 7.1.1 动态库，分别加载未修改的 gst-libav 1.26.1 和私有音频模块。完整上游 profile 能查询到 `avdec_h264`，私有 profile 无法按名实例化该工厂。两者对相同压缩音频的实际输出均逐字节相等。

| 公开测试音频 | 比对的 PCM 字节数 |
| --- | ---: |
| 生成的 WMAv1 | 90112 |
| 生成的 WMAv2 | 90112 |
| WMA Pro 双声道 | 720896 |
| 生成的 AAC | 94208 |

WMA Pro 使用 FFmpeg FATE 的校验固定样片。主机测试中的 H.264 适配器仅供工厂检查，不提交视频帧。设备功能验收仍需在目标 Wine 进程中运行私有注册表预检，并确认实际 MF 视频输出及音频播放。[FATE WMA Pro 样片](https://fate-suite.ffmpeg.org/wmapro/Beethovens_9th-1_small.wma)
