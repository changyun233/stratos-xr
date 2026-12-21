# 1920×1080 普通窗口的游戏帧计时

## 目标与判定

主菜单和自由飞行地图各取一个预先标记的连续 120 秒窗口，分别判定。对同一游戏交换链的相邻成功呈现取帧间隔，选最长的 `k = ceil(N/4)` 个间隔。若单位为纳秒，慢四分之一帧率为 `k × 10⁹ / sum(最长 k 个间隔)`。36 FPS 对应这组间隔平均至多 27.777… ms。单一第 75 百分位数、全局平均 FPS 均无法代替该指标。场景切换置于两次采样之间。保留场景内的停顿、长帧与未成功提交期间的等待。采样前后各保留守卫帧以发现起止位置的停顿；失焦、交换链更换或中途退出时标记本次未完成。

固定游戏构建、同一场景视角、窗口焦点、图形预设及设备显示模式。核对 2D 游戏选项中的渲染比例 100%、原有抗锯齿、动态分辨率关闭、帧生成关闭，并核对游戏缓冲和 WSI 表面均为 1920×1080。最后两项尺寸本身不能验证内部渲染精度。先排除低于 36 的游戏限帧、`dxgi.maxFrameRate` 和 `VKD3D_FRAME_RATE`。记录热状态、供电、测试顺序以及缓存是否已经复用。[Android 热状态 API](https://developer.android.com/games/optimize/adpf/thermal)

## 计时位置与构建

DXVK 的 `DxgiSwapChain::Present` 和 `Present1` 汇合到 `PresentBase`，D3D12 后端异步调度 vkd3d-proton 的 `dxgi_vk_swap_chain_present_iteration`。该函数在 WSI 被遮挡或不可用时可提前退出，在交换链过期时可重试。计时补丁在释放队列锁之后，要求 `vkQueuePresentKHR` 的整批返回值和单链结果都为成功或次优，再记录一次当前请求。失败重试不计，重试成功时计一次。面板重投影、Winlator 窗口重绘和系统合成不会在这个位置生成样本。该数值描述游戏窗口的成功提交速率；显示引擎仍可延后或丢弃已经入队的图像。[Vulkan 呈现语义](https://docs.vulkan.org/refpages/latest/refpages/source/vkQueuePresentKHR.html) · [DXVK 调用入口](../external/Proton/dxvk/src/dxgi/dxgi_swapchain.cpp) · [vkd3d 交换链](../external/Proton/vkd3d-proton/libs/vkd3d/swapchain.c)

从仓库根目录构建。产物为 `build/window-present/d3d12core.dll`。脚本复用标准 ARM64EC 编译选项、Turnip ROV 补丁以及着色器缓存版本标识，只在独立构建目录应用计时补丁。部署到独立窗口前缀时保留原 DLL。编译器来自现有 `build/fibers/toolchain`。[构建脚本](../scripts/build-window-present.sh) · [计时补丁](../patches/vkd3d-proton/window-present.patch)

```sh
./scripts/sync-submodules.sh --with-vkd3d-build
./scripts/build-window-present.sh
```

在游戏进程环境中设置 `VKD3D_WINDOW_PRESENT=1`，并确保前缀私有的 `C:\stratos-xr` 已存在。每个交换链新建一个 `window-present-<Wine PID>-<链序号>-<启动 tick>.csv`。通过游戏 Wine PID 和与主窗匹配的尺寸选定文件，多条同尺寸交换链无法区分时本次不足以验收。CSV 依次给出请求序号、QPC 换算的单调纳秒、WSI 宽高、游戏交换链源图像宽高。序号跳跃保留，仍使用两次实际成功之间的完整耗时。缓存到一秒或 8 KiB 左右批量写入，正常销毁时写出剩余数据，写入失败则停止该文件采集。异常退出可能缺失末批，应确认采样窗口被实际数据完整覆盖。

在诊断轮可用内置 `VKD3D_QUEUE_PROFILE` 查看 PSO、提交和等待事件；其 `vkQueuePresentKHR` 标记也记录失败尝试，缺少每行交换链尺寸。Winlator 的 X11 Present 扩展在 GPUImage 且尺寸等条件匹配时可以直接翻转，否则可能复制；其 MSC 来自固定间隔的换算。可另用游戏 SDK 的 SimConnect `Frame` 事件交叉检查应用视觉帧率，须先验证菜单和地图是否都发送事件。[队列跟踪实现](../external/Proton/vkd3d-proton/libs/vkd3d/queue_timeline.c) · [Winlator X11 呈现](../external/WinlatorXR/app/src/main/java/com/winlator/cmod/xserver/extensions/PresentExtension.java) · [SimConnect 帧事件](https://docs.flightsimulator.com/msfs2024/retail/programming-apis/simconnect/api-reference/structures-and-enumerations/simconnect_recv_event_frame/)

## 等画质对照实验

| 假设 | 仓库中已有证据 | 如何验证并选择改动 |
| --- | --- | --- |
| DXIL → SPIR-V 编译造成长帧 | 旧 VR 地图里渲染线程等待 ACE 工作者，CPU 样本落入位码读取和 SPIR-V 生成。记录过独立 SPIR-V 缓存文件 | 在同一份着色器和驱动版本上分别测试标识符缓存和序列化 SPIR-V 缓存，各自比较冷启动、同目录重启。确认实际读取缓存和编译时间，再比较两个窗口的慢帧 |
| 统一内存回收或后台工作抢占 | 普通窗口加载阶段多次出现大量换页与系统回收，另有失焦后的 CPU 集缩小。加载期 FEX 热点已有符号采样 | 保留 4/5 GiB DXGI 钳制及映射合并。先在菜单/地图重测主线程运行、等调度、换入及内存压力与慢帧的时间关系。在显示内容相同的前提下，单独测试后台解码减负或已验证的文件页共享 |
| 窗口复制或等待限制呈现 | vkd3d 的呈现过程中含 GPU blit，Winlator 接收端可能执行 flip 或 copy。当前缺少普通窗口 1080p 的拷贝耗时 | 核对驱动实际呈现路线及 X11 的匹配条件。短诊断轮比较排队、GPU 时间、接收端拷贝与合成；只有确认发生且占用明显时，测试等格式等尺寸的原缓冲复用，校验同步与画面 |
| 固定帧率上限或节拍失配 | vkd3d 可由环境变量或 DXGI 设置主动睡眠。旧 VR 轻量镜像配置曾设置 70% desktop scaling | 记录同步间隔和限帧配置，在相同 1080p 原生画质下，仅改变一个限帧项。比较等待分布和慢帧。保持同一显示刷新率，独立验证计时开关对帧率的影响 |

旧 VR 地图的 2.14 FPS、启用 SPIR-V 缓存后约 13 FPS 以及普通窗口的加载时间涉及不同工作负载。它们能指引诊断，无法给出本次 1080p 两场景的性能上限。实际可行性取决于两段完整的同配置真机样本。[既有真机记录](../perfetto_analysis_report.md) · [测试过的缓存选项](../configs/vr-spirv.env) · [缓存选项语义](../external/Proton/vkd3d-proton/README.md#shader-cache)

## 如何区分 GPU 工作与窗口等待

同场景的短诊断轮中，用当前应用 UID 和实际 GPU ID 过滤 `gpu_work_period`。仅在时间段完整、无重复记录时，用活跃纳秒总和除以这些周期覆盖的墙钟时间。同时报告设备 GPU 频率、设备级 `gpubusy`、游戏渲染线程的运行和等待时间。UID 还包括同宿主的合成与后台进程。将 Windows QPC 与 Android 轨迹关联时需校准时钟或使用共同的采样边界。[仓库的 GPU 与调度查询](../tools/xr/pressure.sql)

| 同一窗口的证据 | 下一项区分实验 |
| --- | --- |
| GPU 活跃比例高，渲染线程持续提交 | 在呈现 blit 的命令缓冲内用一对 Vulkan timestamp 作稀疏采样，读回时复用原有 slot 的已完成 timeline。结果含布局转换和管线气泡。它能估计移除呈现拷贝可能挽回的时间量级。若 blit 很短，转查游戏绘制和计算着色器。完整 PSO 时间戳分析须单独启用 profiling 构建，其中的屏障会改变并行度。 |
| GPU 未跑满，Present 耗时长 | 区分 DXGI 请求入队到后一 callback 开始的等待、`vkAcquireNextImageKHR`、slot 重用 timeline、队列锁、`vkQueueSubmit2` 和 `vkQueuePresentKHR` 各自的 CPU 墙钟时间。无 `KHR_present_wait` 时，callback **末尾**还可能为下一帧提前 acquire。应用的 Present 等待已提交请求可达 80 ms 超时，下一帧还需等前一请求，不能把这段归入 GPU 绘制。 |
| CPU 低频提交、GPU 空转 | 查游戏帧率设定、DXGI 同步间隔和实际 WSI 模式。队列空闲时 vkd3d 可能在应用 Present 线程同步查询 surface capabilities；固定版本 Wine 再查询宿主能力以及窗口大小。分别计时后再决定是否优化窗口查询。未查实前优先保留最小化、窗口调整与恢复语义。 |

`dxgi_vk_swap_chain_record_render_pass` 在常见同尺寸路径执行一次 GPU blit。等输入输出尺寸和格式时可对比逐位 `vkCmdCopyImage`，须同时匹配 transfer usage、样本数、同步 stage 及图像布局。该实验仍有一次整帧读写。直接复用 WSI 图像涉及应用 backbuffer 生命周期、WSI 任意 acquire 顺序和重建，单纯略过 blit 会留下错误图像。Wine 的 `surface_get_fshack_dpi` 还可能在游戏窗口 DPI 与原生 DPI 不同时启用额外的计算着色器缩放。先核对实际加载的 Wine 源码版本和启动信息 `Enabled fullscreen hack on swapchain`。若该路径正在使用，可在两侧均为原生 1080p 的条件下对比窗口 DPI 匹配的配置，检查清晰度、颜色和指针位置。[vkd3d 呈现与同步](../external/Proton/vkd3d-proton/libs/vkd3d/swapchain.c) · [Wine Vulkan 窗口处理](../external/Proton/wine/dlls/win32u/vulkan.c) · [Vulkan 设备时间戳](https://docs.vulkan.org/refpages/latest/refpages/source/vkCmdWriteTimestamp2.html)

运行中的 VSync 对照优先通过游戏选项 Apply。DXVK 每次 Present 会根据同步间隔更新目标限帧。vkd3d 支持兼容的 maintenance1 模式时可逐帧选模式，其他情况下可能重建交换链。待重建稳定后重新标记场景区间。固定 `dxgi.syncInterval` 会覆盖游戏传值；`VKD3D_FRAME_RATE` 在交换链初始化时生效，启用后会忽略 DXGI 的限帧更新。运行中外部修改配置文件不能改写已解析的选项。FIFO 强制按垂直消隐出队，MAILBOX 可能以新图像替换待显示的旧图像，IMMEDIATE 可能撕裂。切模式后的吞吐收益还应核对实际显示节拍。调整前缀或游戏配置即可开展这些实验，设备系统策略无需修改。[DXGI 限帧实现](../external/Proton/dxvk/src/dxgi/dxgi_swapchain.cpp) · [Vulkan 呈现模式](https://docs.vulkan.org/refpages/latest/refpages/source/VkPresentModeKHR.html)
