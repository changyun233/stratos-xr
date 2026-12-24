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

## 每条流单槽复用测试

空闲容器切换器只改独立 xuser-4 的 system32 和私有备份目录。
每次切换都要先退出该容器的 Wine 服务。Winlator 共用的 Proton 和
Bionic 库保持原样。需要先在本机设置 ANDROID_SERIAL。

```sh
bash scripts/build-mf-pool.sh --offline
# 将 build/mf-pool-current 指向上一步输出的 run.XXXXXXXX/artifact 目录
bash tests/mf-pool/test.sh
python3 -B scripts/window_mf_pool.py install
# 使用已有严格硬解配置的空闲会话
python3 -B scripts/test-mf-4k.py --profile hwavc.XXXXXX --pool
# 正常退出空闲会话后，游戏试验可在 --steam-tray --gpu-color --conversion-meta 后加 --mf-pool
# 试验结束先关闭 Wine，再还原原库
python3 -B scripts/window_mf_pool.py restore
```

同名 Wine 内建模块会优先查找 Proton 安装目录中的原件。单独改
system32 文件，加载日志仍显示 0x140000 的原始镜像，180 帧
调用了 180 次 MFCreateMemoryBuffer。为使 WINEDLLPATH 生效，两个
架构的导出表都使用独立名称 stratosmfpool.dll，原始 COM 路径保留。
同名私有 Unixlib 是逐字节核对过的原发行版副本。测试期间须用上述
专用启动命令，其他会话开始前先还原。

2026-12-22 的 NV12 样片实验使用合成源的 180 帧及每帧时间戳。
原版、候选关闭、候选开启的全部指纹和 PTS 一致。两次开启均为
179 次复用和 1 次新建。性能统计只使用未开逐帧哈希的四次观测。

| 顺序 | 开关 | 读取毫秒 | Wine 进程 CPU 毫秒 |
| --- | --- | ---: | ---: |
| A1 | 关 | 1553 | 2100 |
| B1 | 开 | 875 | 1060 |
| B2 | 开 | 883 | 1050 |
| A2 | 关 | 1566 | 2110 |

每帧的实际复制仍在。引用未归还时走普通分配路径。结束、跳转、
停播和关闭会弃用旧池。该对照只衡量视频读取，不能外推整轮启动耗时。
