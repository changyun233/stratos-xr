# 在 Adreno 上校验 4K 原始视频转换

模块只处理已解码的逐行 3840×2160 NV12 → BGRA8。它不注册编解码器。AVC 仍由硬件插件交给高通 MediaCodec。沿用 GStreamer 1.26.1 的 videoconvertscale 源码及工厂，用[独立补丁](../../../patches/gstreamer/raw-color.patch)在协商后选用 Vulkan。其他格式、缩放、非默认颜色处理或 GPU 失败继续使用 GStreamer 原来的原始像素转换器。测试程序逐帧检查 GPU 完成计数，回落时该轮测试失败。

## 构建和独立对照

先按 [color-speed](../color-speed/README.md) 准备官方 gst-plugins-base-1.26.1 归档。默认路径为 build/color-speed/gst-plugins-base-1.26.1.tar.xz。沿用 GStreamer 1.26 头文件、NDK 27 和 Bionic 库。构建命令从项目根目录运行。

```sh
scripts/build-gst-stratos.sh --conversion-meta
tools/media/color-filter/build.sh
```

独立测试需要空闲的调试容器。选择设备后，以下命令只在新建的私有目录中运行合成图像对照。每次运行会保留可复查的测试二进制和临时目录名。命令不安装插件到系统目录或正在运行的前缀。

```sh
python3 -B scripts/window_color_test.py serial 10
python3 -B scripts/window_color_test.py auto 10
```

- serial 要求线程属性为 1，逐字节对照完整的单线程参考。
- auto 要求线程属性为 0 且 GLib 报告 8 个 CPU，按 GStreamer 1.26.1 的 8 个 270 行分区匹配原库。实机参考直接来自同一 libgstvideo 的自动线程模式。两套路径的垂直色度行配对存在[已复现差异](../color-speed/README.md)，不能交叉用作正确性凭据。
- 两者使用同一输入色度位置 MPEG-2、BT.709 限幅、sRGB 输出。每帧输出共 33177600 字节。计时包含首次 Vulkan 设备和管线初始化，参考运算及像素比对耗时另计。
- 每个活动转换器的两个 4K 缓冲名义合计约 43.5 MiB，另有 Vulkan 驱动开销。在重协商、停止或析构时释放。转换最多请求等待 fence 10 秒，释放时再等 1 秒。若仍无法确认提交完成，则保留在途对象至进程退出，并拒绝该模块后续创建，避免提前销毁 GPU 在用的资源。
