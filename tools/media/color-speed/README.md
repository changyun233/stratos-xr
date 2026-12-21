# 4K 原始视频转换对照

本工具只测原始像素转换。它在进程内生成逐行 3840×2160、BT.709 限幅、MPEG-2 色度位置的 NV12，输出 BGRA，目标色彩标签为 sRGB。它使用 GStreamer 默认转换选项，只显式设置线程数。程序清空插件搜索路径，直接调用 GstVideoConverter。无需媒体文件、编解码器、Wine、游戏或设备登录。构建与测试脚本不会连接设备或替换插件。

## 构建与验证

从仓库根目录运行。Android 构建读取现有 `build/gst-stratos/sysroot/usr/lib`，可用 `GST_STRATOS_BUILD` 指向已有 sysroot 的父目录。若尚无该目录，可先运行 `scripts/build-gst-stratos.sh --conversion-trace`，再将 `GST_STRATOS_BUILD` 指向 `$PWD/build/gst-stratos-review`。仅使用其中的 Bionic 库。头文件可使用该脚本所用的缓存或指定 `GST_ANDROID_SDK_ROOT`，NDK 默认版本为 27.0.12077973。

~~~sh
tools/media/color-speed/build.sh
tools/media/color-speed/test.sh
tools/media/color-speed/test.sh --qemu
~~~

第一条命令生成 Android API 28 AArch64 ELF `build/color-speed/color-speed`，并列出该产物与链接时使用的 libgstvideo 的 SHA-256。应核对设备已有库的真实文件哈希。本次目标是 GStreamer 1.26.1，libgstvideo-1.0.so.0.2601.0 的值为 `f533625da2962f8231248b4da15ba70fb6274de45d6d79053456119a4036a239`。

主机验证需要 pkg-config 和 GStreamer video 开发包，检查错误参数及单线程全帧一致性。可设置 `SANITIZE=1` 启用地址与未定义行为检查。x86 主机用标量版本做对照。可选的 `--qemu` 还需 aarch64-linux-gnu-gcc、相应静态 C 库和 qemu-aarch64，使用三组 4K 随机、梯度和交替色度图像比对 ARM NEON 与标量内核，只验证结果。

## 独立运行

在设备空闲时，从可执行的私有目录启动已校验的单个 ELF。下例中的 `imagefs` 为当前 Winlator 镜像根目录绝对路径。参数分别为计时帧数 1 至 1000 和工作线程数 1 至 16，只接受无前导零的十进制正整数。设置只作用于本次进程。

~~~sh
LD_PRELOAD= LD_LIBRARY_PATH="$imagefs/usr/lib" ./color-speed 30 8
LD_PRELOAD= LD_LIBRARY_PATH="$imagefs/usr/lib" ./color-speed 10 1
~~~

- 对每一帧轮换三种转换的执行次序，分别为 GStreamer 单线程、GStreamer 指定线程数、NEON 指定线程数。各自同步返回后再继续。每个工作线程负责完整的垂直插值行对，主线程也参与。首行、末行与最右列复制边界色度。奇宽、奇高和额外行填充均不在测试范围内。
- 开始的三帧为交替色度、限幅随机和全字节随机，参与校验，不计时。后续每帧重新生成确定性数据，含范围外的压力值。每帧以 16 个明暗像素标记序号，核对三个输出的序号和 alpha，再对三对 BGRA 缓冲区各比较全部 33,177,600 字节。首个差异报告帧号、位置、通道与不同字节数。末行的三项差异计数以帧为单位，包含预热帧。帧序检查不涉及媒体时间戳或解码顺序。
- `wall_ms/frame` 包含等待工作线程完成的时间，`cpu_ms/frame` 是该进程所有线程的合计 CPU 时间。数据生成、全帧比对和统计输出不计入转换时间。三个 BGRA 缓冲区和一个 NV12 缓冲区总计 111,974,400 字节，约 106.79 MiB，逐帧复用。`peak_rss_kib` 还包括运行库、线程和转换器工作区，无法读取时为 -1。
- 只有三组比较全部一致且 `order_errors=0` 才输出 PASS 并返回 0。结果不等返回 1，参数或初始化检查失败返回 2。单线程通过不能替代多线程验收。若 `gst1_vs_gstN` 非零，应保留失败结果并定位基线差异。主机 GStreamer 1.28.10 使用 8 线程时，交替色度图从第 270 行（从 0 开始）出现差异。设备上的版本需单独核实。
- NEON 保留水平方向共址插值、垂直方向 3∶1 插值、逐项有符号定点截断、饱和与通道顺序。此内核仅供该固定布局对照，未接入插件。通过本测试只能说明合成帧在这些参数下匹配，无法证明其他协商格式、色度位置或实际场景的收益。

## 独立定位 1.26.1 的行配对差异

PICO 的单线程对照共 13 帧，三方逐字节一致。8 线程对照共 33 帧，NEON 每帧都与 GStreamer 单线程一致，GStreamer 8 线程每帧都与两者不同。三方均未检测到帧序错误。8 线程的第一张垂直交替色度图从第 270 行开始有 21,761,280 字节不同。该运行仍判为 FAIL，不能将 NEON 作为已验证的等价替换。

可从 [GStreamer 官方源码目录](https://gstreamer.freedesktop.org/src/gst-plugins-base/) 取得 [gst-plugins-base-1.26.1.tar.xz](https://gstreamer.freedesktop.org/src/gst-plugins-base/gst-plugins-base-1.26.1.tar.xz)，按以下方式复现。脚本只读本地归档，核对[官方摘要](https://gstreamer.freedesktop.org/src/gst-plugins-base/gst-plugins-base-1.26.1.tar.xz.sha256sum)，需要主机至少 8 个可用逻辑处理器、Python 3 和 GStreamer 开发环境。

~~~sh
tools/media/color-speed/test-partition.sh build/color-speed/gst-plugins-base-1.26.1.tar.xz
~~~

该对照直接编译 1.26.1 的 video-converter.c、video-chroma.c、video-format.c 和 video-orc-dist.c，使用发行包内 C 实现以及主机的 GStreamer 核心与支持库。它只验证分块对像素的影响，不运行 NEON 或计时。临时副本在退出时清理。

1. [分块代码](https://github.com/GStreamer/gstreamer/blob/1.26.1/subprojects/gst-plugins-base/gst-libs/gst/video/video-converter.c#L3331-L3345)将 2160 行 BGRA 均分成 8 个区间，每段从 270 的倍数开始。每个区间有独立的行缓存。
2. [逐行视频的垂直上采样](https://github.com/GStreamer/gstreamer/blob/1.26.1/subprojects/gst-plugins-base/gst-libs/gst/video/video-chroma.c#L997)每次按两行处理，偏移为 -1。[上采样取行](https://github.com/GStreamer/gstreamer/blob/1.26.1/subprojects/gst-plugins-base/gst-libs/gst/video/video-converter.c#L2976-L3003)仅在起点小于 1 时使用偏移，首段配对为 (-1,0)、(1,2)、(3,4) 等，负数和末尾越界行夹到边缘。第二段从 (270,271) 开始，后继配对全部以偶数行开头。
3. [NV12 解包](https://github.com/GStreamer/gstreamer/blob/1.26.1/subprojects/gst-plugins-base/gst-libs/gst/video/video-format.c#L1594-L1617)使偶数行及其下一行共用同一色度行。此时 3∶1 插值的两项相等，垂直混合失效。影响贯穿后七段。垂直交替图的最后一行本来就夹到边缘，实际改变第 270 至 2158 行，1889 × 3840 × 3 正好等于实机的差异字节数，alpha 不变。

测试用单线程首尾两行作纯色端点，对照整幅图每个输出字节。只沿水平方向改变色度时，2、4、7、8 线程均无差异。只沿垂直方向改变时，分别有 1079、1619、923、1889 行不同，均与行配对预测吻合。7 线程的分段步长是奇数 309，偏移只发生在非零偶数起点的分段。只在临时副本中将双行偏移 -1 的首次请求对齐到同一行对后，两种图、四种线程数均与单线程一致。这个对照未验证其他布局、缩放、隔行或其他色度位置，不能用于替换运行库。
