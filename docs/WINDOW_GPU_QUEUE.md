# 1080p 游戏图形队列诊断

现有 `window-blit` 采样测量 vkd3d 呈现阶段的传输或绘制，范围到不了游戏本身的图形命令。hw19 加载末段三次 blit 样本约为 0.224–0.252 毫秒。hw17 活动地图的 4.640 秒、64 个呈现间隔中，应用 UID 的 GPU 活跃占比为 69.3%，约合 50.26 毫秒/间隔。这两组测量来自不同场景，且 UID 数值包含同 UID 的其他 GPU 工作。hw17 活动与静置的原始轨迹分别有 14 和 12 条 `gpu_work_period`，均没有 GPU render-stage slice。现有记录无法把每一帧的时间拆给各条 D3D12 队列。[Perfetto 报告](../perfetto_analysis_report.md) · [核对 GPU 字段的 SQL](../tests/window-gpu-queue/trace-coverage.sql)

两张 DXGI backbuffer 由游戏使用，三张 Vulkan WSI 图像是呈现目标。同尺寸 1080p 的非空路径每帧做一次 `vkCmdBlitImage`，全屏着色和清除在其他分支。把 DXGI 资源直接绑定到 WSI 获取的图像需要处理稳定资源身份、图像所有权和获取/归还时序。Winlator 的 2D Present 在零偏移、两侧均为 GPUImage 且 drawable 尺寸匹配时直接引用 pixmap，再做窗口合成。否则走 `copyArea`。DRI3 导入的 drawable 宽度可能来自 stride，现有记录无法确认这次运行选择 FLIP 还是 COPY。[vkd3d 交换链源文件](../external/Proton/vkd3d-proton/libs/vkd3d/swapchain.c) · [Winlator Present 源文件](../external/WinlatorXR/app/src/main/java/com/winlator/cmod/xserver/extensions/PresentExtension.java) · [DRI3 导入源文件](../external/WinlatorXR/app/src/main/java/com/winlator/cmod/xserver/extensions/DRI3Extension.java)

## 隔离构建

```sh
bash scripts/build-window-gpu-queue.sh
bash tests/window-gpu-queue/selftest.sh
SANITIZE=1 CC=clang bash tests/window-gpu-queue/selftest.sh
```

构建使用固定 vkd3d-proton 版本 `b5cecb26d2854208bb63d221357095168710c516`，在既有 paced WSI 补丁序列之后应用 [队列诊断补丁](../patches/vkd3d-proton/window-gpu-queue.patch)，保留着色器缓存键。产物在 `build/window-gpu-queue/d3d12core.dll`，ARM64EC SHA-256 `d7b96db907082cca122ad4bdd1f95409581dd1875a8035658166db6b1a2b20b8`。

## 独立运行和回退

等当前实验退出且同步完成后，在空闲的测试容器中安装并启动。两步均要求完整写出三个选项，校验固定 DLL 哈希和标记，并拒绝源快捷方式或容器中预设的诊断、交换链图像数和 Turnip 算法覆盖。`--gpu-queue` 与 `--alloc-stats`、`--blit-timing`、`--four-images`、`--turnip-profiled`、`--control` 互斥。

```sh
python3 -B scripts/window_1080.py install --gpu-queue --pace --wsi
python3 -B scripts/window_1080.py launch --gpu-queue --pace --wsi
```

启动时只在单次使用的私有快捷方式加入 `VKD3D_WINDOW_GPU_QUEUE=1`，原有 Present 测量仍启用。首次成功的 1920×1080 Present 选定 DIRECT 队列和交换链，下一帧开始记录。捕获写在前缀私有目录 `C:\stratos-xr`，`window-gpu-queue-*.csv` 与常规 Present CSV 使用相同 PID、链 ID 和 tick 后缀。只将对应的数字 CSV 导出到本地。

```sh
python3 -B scripts/window_gpu_queue.py build/window-gpu-queue/capture.csv
```

退出并完成同步后，`install --alloc-stats --pace --wsi` 可切回分配诊断版，`install --pace --wsi` 可切回普通 paced WSI 版，`install` 可切回常规 1080p 版。恢复首次安装前的 DLL 和画质用 `restore`。即使本机的 GPU 队列诊断构建目录已移除，启动器仍能识别已安装的诊断 DLL 并回退。

`presented=1` 表示成功呈现，`0` 表示请求没有成功，`2` 表示换链、尺寸变化、请求不连续或者析构时最后一帧尚未闭合。直接队列的 `skipped` 是没加探针的批次数，包括 split/fallback、原始命令缓冲超过 64 个、查询槽已满以及诊断停止后的剩余批次。`missing_readback` 是探针已经提交、最终没有合格时间戳结果的批次。`complete=1` 要求成功呈现且全部已见游戏批次均有样本。部分覆盖时，`max_measured_gpu_span_ns` 仍给出已测样本的最大值。

## 同步、读回与成本

- 两个预录制 marker 命令缓冲插在同一原始普通提交的首尾，保留原有批次、命令顺序和 wait/signal 描述。诊断没有新增提交调用、栅栏、信号量、应用等待调用或图形 barrier，也不依赖调试标记扩展。时间戳和查询重置本身具有 Vulkan 设备执行依赖，会带来观察成本。要求严格零新增设备依赖时，只能依赖平台已有的逐队列硬件轨迹。[Vulkan 时间戳](https://docs.vulkan.org/refpages/latest/refpages/source/vkCmdWriteTimestamp2.html) · [查询重置与结果](https://docs.vulkan.org/spec/latest/chapters/queries.html)
- 现有 `ALL_COMMANDS` timeline 达到记录值后，才无等待地读取两个查询。要求驱动操作成功且两个 availability 均非零。首次未就绪保留槽到下一次检查，第二次未就绪记缺样并在已确认的执行完成条件下回收槽。查询位宽回卷只能在主机观测窗口短于一个完整周期时解释。批次区间可能包含流水线间隙和队列依赖，跨不同队列的帧归属及 GPU 忙时总量仍未知。
- 每个启用的逻辑队列固定分配 11,944 字节诊断主机状态，其中包含 8 KiB CSV 缓冲和 32 个槽。ARM64EC Clang 布局与宿主夹具一致。每队列另外创建一个命令池、64 个轻量 marker 命令缓冲和一个 64 项时间戳查询池，驱动侧实际占用依设备而定。耗尽时直接略过新探针。CSV 在现有 Present worker 或退出时批量写出，启用后的写入与读回开销需要在目标设备对照。
- 逻辑队列销毁复用原 timeline 等待。未能确认完成时，诊断对象在原有 unmap 锁内移交物理队列，复用原 `vkQueueWaitIdle` 再释放。物理队列未确认 idle 时再检查现有 timeline，已确认设备丢失时允许销毁；仍无完成证明时保留 Vulkan 对象并记录警告，避免释放可能在用的对象。该物理队列有待释放对象时，后续执行不再加探针。

常规及 ASan/UBSan 自测覆盖原提交描述、32 槽耗尽、延后回读、availability、回卷、多链终止、查询池初始化失败和异常销毁转交。测试使用 Vulkan/Win32 mock，LeakSanitizer 按沙箱条件关闭。设备端计时正确性与开关扰动需要另行实测。
