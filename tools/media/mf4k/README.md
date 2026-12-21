# Wine SourceReader 4K 硬解对照

使用相同的 3840×2160p30、BT.709 限幅合成片，比较 SourceReader 请求 NV12 和 I420 的成本。主机从原始测试图编码 180 帧 AVC，只解析 MP4 与 SPS。设备视频解码器必须为 `c2.qti.avc.decoder`。

先准备项目的 LLVM-MinGW、Android NDK 和 GStreamer 头文件，以及 [硬解插件](../gst-stratos.md) 和 [音频专用模块](../audio-only/README.md) 的本地构建产物。使用已经启动、空闲且启用 map_merge_shim 的 xuser-4 测试 Wine 会话，指定该会话已有的私有硬解配置目录名。将命令中的 `hwavc.XXXXXX` 换成实际目录名。需要选择设备时使用 `ANDROID_SERIAL`。

```sh
scripts/test-mf-4k.py --profile hwavc.XXXXXX
```

命令在主机新建 `build/mf-4k-private/run.XXXXXX` 并输出路径。默认 Proton 目录为 `11.0-2-arm64ec-7`，可用 `--proton` 指定当前会话的目录名。脚本核对测试容器、唯一 wineserver、映射合并库、客户端和探针空闲状态，按本地 SHA-256 验证审计器和参与实验的 16 个模块。设备文件仅写入新建的 `C:\stratos-xr\mfprobe.XXXXXX`。每轮都建立临时白名单注册表并审计，退出时仅清理本轮注册表临时目录。探针包保留在所打印的位置，不覆盖原配置、注册表或游戏文件。

先分别验证 180 帧的 Y/U/V 指纹、PTS、硬解输出元数据、EOS 与关闭状态。任一项不符即停止。随后关闭逐帧指纹和 pad 观测，按 NV12、I420、I420、NV12 测量四次。报告从读取到 EOS 的墙钟与 Wine 进程 CPU 毫秒数。进程 CPU 可包含多线程并行时间，线程快照缺失时标记 unavailable。单次合成对照不能直接推断游戏帧率或 GPU 收益。

只构建或复核本地日志时分别使用以下命令。两者都不会访问设备。

```sh
scripts/build-mf-4k.sh
scripts/test-mf-4k.py --summarize build/mf-4k-private/run.XXXXXX
```
