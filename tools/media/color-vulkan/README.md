# 4K NV12 → BGRA 硬件 Vulkan 对照

这是单帧在途的 Android API 28 独立原始像素基准。输入固定为 3840×2160、紧密排列的逐行 NV12、BT.709 限幅、MPEG-2 色度位置，输出为 BGRA8。所有帧都在内存中生成。它使用 Android Vulkan loader，仅接受提供 compute 队列的 Qualcomm 集成 Adreno GPU。管线创建、同步或硬件选择失败会退出。运行只需一个 ELF，不加载 GStreamer 插件或解码媒体。

在仓库根目录构建并离线验证。

```sh
tools/media/color-vulkan/build.sh
```

脚本用 `glslc` 生成 Vulkan 1.0 SPIR-V，用 `spirv-val` 验证后嵌入 ELF。主机另将同一份着色器整数运算与相邻 `color-speed/kernel.h` 的标量参考进行 4 个完整 4K 帧的字节比对。该步骤只验证运算和边界。设备执行时由 Android AArch64 的已检查 NEON 参考重新验证实际 GPU 输出。此前独立 GStreamer 1.26.1 单线程实测证据见 `build/color-speed/hw6p1.txt`。

复用时包含 `gpu.h`，编译 `gpu.c` 时加入 `-Ibuild/color-vulkan` 以读取生成的 `shader.h`，并链接 `-lvulkan`。`stratos_gpu_convert` 接受独立的 Y、UV 和 BGRA 指针及字节 stride，支持各平面的行填充。基准专用宏 `STRATOS_GPU_BENCH` 启用分段计时和 GPU 时间戳。

转换提交后用 10 秒超时等待 fence。释放时若仍有未确认完成的提交，会以 1 秒超时再次等待。如果仍无法确认提交已完成或设备已丢失，Vulkan 对象和映射保留至进程退出，该模块会拒绝创建后续上下文。

从已获授权的空闲设备私有目录运行。示例为 3 帧预热后计时 10 帧。

```sh
./color-vulkan 10
```

正整数参数 1 至 1000。默认使用该进程实际可见的 Android Vulkan 驱动。在另一合法驱动环境中复测时，以开头打印的设备名、driverVersion、设备 ID 和内存类型核实两轮。系统驱动的结果只代表该驱动。输出格式及测量边界如下。

| 输出 | 每帧覆盖范围 |
| --- | --- |
| `neon_reference` | 单线程 NEON 同步转换 |
| `cpu_upload_flush` | CPU 将 NV12 复制到持久映射的存储缓冲区，非一致内存另做 flush |
| `submit_wait` | 复位 fence、提交已录制的 compute 命令、等待该帧 fence 完成 |
| `invalidate_cpu_readback` | 对非一致内存做 invalidate，然后将 BGRA 复制回普通 CPU 缓冲区 |
| `end_to_end` | 从 NV12 的 CPU 复制开始直到普通 CPU 输出可用；上面三个 GPU 路径阶段之和 |
| `gpu_dispatch_ms/frame` | 队列支持时间戳时，取 dispatch 前后 GPU 时间戳差；含 GPU 管线与访存耗时 |

前五项分别输出单调墙钟和全进程 CPU 毫秒均值。填充输入、编译管线、取回时间戳和全帧比较在计时区外。输入固定时每个输出像素先分别做相邻色度行上的水平舍入，再做竖直 3∶1 插值；每个有符号矩阵乘积独立截断，饱和到 8 位，并写入 alpha=255。预热包括交替色度、限幅随机与全字节随机，所有帧带序号图案。每个实际输出的 33,177,600 字节均与当帧参考比较。首个差异或任何 Vulkan 错误使该轮失败。

两个映射的 Vulkan 存储缓冲区和两个普通 CPU 缓冲区逐帧复用。按有效载荷合计 111,974,400 字节，约 106.79 MiB，程序另报告按驱动对齐后的 Vulkan 分配量与进程峰值 RSS。RSS 对 GPU 页的记账取决于驱动，不应直接加到分配量上。这个设计保留完整 CPU 输入、输出边界，适合比较 Wine 的系统内存消费者。解码器表面导入、渲染纹理直连、播放器掉帧和游戏启动时间均需单独验证。
