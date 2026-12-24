# PICO Space Pro 上的 D3D12 Direct 实测

2026-12-24，B3110，Proton 11 ARM64EC，Turnip Gen8 V37，独立测试容器 xuser-4。仅用于已有 Steam Win32 测试环境。

渲染线程绑核默认在 `scripts/build-pico.sh --quad-xr` 中随 `STRATOS_EXCLUSIVE_PRIME=1` 一并启用（`--exclusive-prime` 仍可单独用于非四视图构建）。

**当前复测入口**　已有账号会话使用下文的 `--game-webview` 路径。四视图样例验证通过后，可按[塞多纳静态座舱流程](SEDONA.md)复测。早期普通 `--game` 和 WebView 的认证现象分别记录在下文。

## 无线 ADB

仅在可信网络上使用。USB 授权后通过 `adb devices -l` 确认序列号并赋给变量 `usb`。用 `adb -s "$usb" shell ip -4 addr show wlan0` 查询头显的局域网地址并赋给变量 `ip`，去掉子网前缀长度。

```bash
adb -s "$usb" tcpip 5555
adb connect "$ip:5555"
export ANDROID_SERIAL="$ip:5555"
adb shell getprop ro.serialno
```

核对无线端的序列号与 USB 一致，再拔线并运行 `adb shell date`。本次测试的量产系统拒绝持久化 TCP 端口。开发机上的 `stratos-pico-adb.timer` 是本地用户服务，依赖已授权的 USB 设备和匹配的网络。头显重启后可能需要短暂接入 USB。该服务及地址、设备编号未纳入仓库，其他主机可直接使用上述命令。

## 观察结果

Khronos hello_xr 1.1.49 使用 `-g D3D12`。双视图对照和四视图都在约 30 秒后正常销毁实例。四视图为每眼一张 960×888 外围图和一张 1440×1440 中心图，双缓冲共 8 个 AHB。宿主使用两个投影层。PICO 空间截图能看到蓝色方块。日志记录了 acquire 和 release 栅栏以及实际绘制和 xrEndFrame 成功。

| 四视图样本 | 宿主提交到第 2100 帧时的新绘制数 | 客户端最后一个统计窗口 | 头显 |
| --- | ---: | --- | --- |
| 佩戴复测 | 2081 | 73.46 fps，P95 14.47 ms | headMoved=1，眼动有效标志 0xf |
| 冷启动脚本 | 2083 | 74.44 fps，P95 14.35 ms | headMoved=0，未检测到有效眼动 |

客户端统计计量应用提交。宿主约 72 Hz，可能复用旧帧。没有测出眼动延迟、深度插帧收益或游戏帧率。本机证据在未纳入版本控制的 build/direct-runs/ 下，包括 quad-live*.txt、hello-quad-pico.png、cold.log 和 cold-host.txt。

## 复现

先按仓库说明准备好已通过 SM 6.7 和旧 VR 验证的 xuser-4、轻量 Steam、游戏文件和匹配的 VKD3D AHB 构建。使用一台已授权的设备。升级 APK 后检查快捷方式引用的原生库路径。先关闭 WinlatorXR，等待同步和 wineserver 退出。

```bash
bash scripts/build-pico.sh --quad-xr --offline
adb install -r build/wxr-quad-xr/app/build/outputs/apk/debug/app-debug.apk
bash scripts/build-stratos-xr-bridge.sh
bash scripts/build-turnip-ahb-enabler.sh
bash scripts/build-hello-xr.sh
bash scripts/build-html-probe.sh
# MSFS 正常播放启动视频所需的私有硬解、音频和颜色转换模块
bash scripts/build-gst-stratos.sh
bash scripts/build-gst-audio-only.sh
bash tools/media/color-filter/build.sh
python3 scripts/xr_direct.py
```

可在四视图前单独运行 `python3 scripts/xr_direct.py --stereo` 做双视图对照。每轮结束后关闭残留显示和 Wine。只有四视图验证通过才创建游戏放行标记。Wine 下仅指定 XR_RUNTIME_JSON 不能保证加载目标运行时，样例先等待启动器验证 HKLM 的 64 位 ActiveRuntime。

```bash
python3 scripts/xr_direct.py --game
bash scripts/live-probe.sh progress
bash scripts/live-probe.sh window
```

启动器检查 Steam 已报告运行、游戏进程存在、两个 shim 和 UMA 限额有效，随后等待当前进程启动时间之后的交换链创建记录。另查独立的 stratos_xr.log、同一宿主进程的新连接和帧计数。旧的样例日志会归档。完成认证后方能验证飞行。不要把 2D 交换链当成 VR 会话。

## 无桌面 CEF 的认证排查

Steam 版本 1769731672，游戏构建 27379955。首轮登录 Steam 并创建 1920×1080 D3D12 交换链，AceApp 窗口 1280×720。选择连接 Xbox Network 后卡在 0% 的 Authentication in progress (8/22)。窗口消息有响应，未出现登录窗口。切换 VR 未发现游戏的 Direct 会话。约 13 分钟后正常关闭窗口。

冷启动复测中，曾有一次轻量客户端在启动游戏前退出，另一次游戏在交换链出现前退出，原因未确定。随后一次延后诊断，01:55:49 再次观察到 1920×1080 交换链创建，窗口有响应，两个探针结果与首次相同。诊断命令现在拒绝在本轮交换链记录出现前运行。

等待游戏窗口稳定后，分别运行以下命令。诊断失败会返回非零状态。

```bash
python3 scripts/xr_direct.py --network-probe
python3 scripts/xr_direct.py --html-probe
```

* 同环境 WinHTTP 匿名 HEAD 请求 Live、Xbox 和 XSTS 根路径均返回 404，仅确认收到了 HTTPS 响应。
* Wine ShellExecuteW 的保留测试地址由 Android 接收并丢弃。此测试不负责处理登录回调。
* 游戏二进制含 STEAMHTMLSURFACE_INTERFACE_VERSION_005。独立探针使用无 AppID 的 SteamClient021 管道，global_user=1，html005=1，html_init=0，release_pipe=1。不能由此推断游戏进程内每个方法的返回值。轻量客户端现有日志中没有浏览器创建或绘制回调证据。
* 对照[主机上的方法跟踪](PHASE1.md)，仍需在轻量端确认 Init、CreateBrowser、HTML_BrowserReady_t 和 HTML_NeedsPaint_t。单独打开外部浏览器缺少游戏等待的内嵌页面回调。探针不读取账号、登录地址或响应正文，不启动桌面 Steam，也不以游戏 AppID 创建第二个会话。

## 测试配置

启用后保留 StratosXR 供后续测试。xuser-4 下 C:\stratos-xr\vr\direct 的 previous 保存旧运行时路径，本次为 meter.json。d3d12core.before 和 steam.before 分别备份 system32 的 d3d12core.dll 和桌面的 StratosSteam.desktop。恢复前需确认游戏和 Steam 已退出，使用该前缀的 Wine reg.exe 将 HKLM\Software\Khronos\OpenXR\1 的 ActiveRuntime 设回 previous 中的值，待 Wine 退出后再恢复上述两个文件。旧 vr.py restore 以原始 wineopenxr 为目标，不能代替这一步。

## 可选的 Android WebView 适配层

仅限现有 xuser-4 的 Steam Win32 测试构建。使用带 pico-blank-webview 补丁的 quad-xr APK，先复测四视图，退出样例后执行以下命令。

```bash
bash scripts/build-webview-client.sh
bash tests/test-html-surface.sh
python3 scripts/xr_direct.py --game-webview
```

启动器核对轻量客户端 steamclient64.dll 的 SHA-256，在测试前缀的 vr/direct/client 下暂存原版客户端和适配层。游戏目录、游戏的 steam_api64.dll 和 Proton 安装目录保持原样。启动器在 Dock 已加载原生客户端后才将浏览器后端发布到该快捷方式的 WINEDLLPATH。游戏通过原版 Steam API 动态加载客户端。此方式不改写 Wine 注册表。适配层按 SDK 1.56 转发 SteamClient020 的接口，只在取得 HTML Surface 005 时使用 Android 后端。Steam、Xbox 的账号验证和许可仍由原始软件负责。

首个方案尝试在 Wine 中为游戏提供 Steam API 兼容库。独立真机探针经原版 flat API 成功完成 Init、BrowserReady 和 Shutdown，但游戏反复在 SteamAPI_Init 前退出，完整保留原版 1,069 个导出名和序号也未解决。当前游戏启动路径不使用此方案。

此实验针对已经由本人登录过的前缀。WebView 只加载 about:blank，禁用网络、脚本、文件和内容访问。它在 Android 确认创建后才通过游戏的 RunCallbacks 交付 BrowserReady。诊断日志只记录方法名和状态。若出现 LoadURL，说明游戏请求导航，此版本不支持交互式登录。不可将浏览器就绪当成认证成功。

Android 的日志标签为 StratosWebView，容器日志为 C:\stratos-xr\vr\direct\surface.log。下一次正常运行 `--game` 会移除启用标志并重建不带适配层的轻量快捷方式。原始接口探针 `--html-probe` 只适用于原版轻量路径。

### 2026-12-24 无桌面 CEF 的成功实测

在同一 xuser-4 前缀，使用此前由本人完成关联的账号。约 02:18:36 启动游戏，02:19:22 创建 D3D12 交换链。选择连接 Xbox Network 后，02:20:14.920 Android 报告空白文档就绪。实际游戏日志依次出现两次 Init、CreateBrowser、DispatchBrowserReady、DeliveredBrowserReady、SetKeyFocus、FreeBrowserReady、SetSize、RemoveBrowser，未调用 LoadURL。退出时出现 Shutdown。

最初的客户端适配能取出结果，游戏却没有设置焦点或尺寸。修正了两个时序问题。创建完成后留出 180 ms 让调用方注册回调。Steam_GetAPICallResult 以独立的 consumed 标志记录取用，保持 SteamAPICallCompleted_t 中的调用编号有效，直至 Steam_FreeLastCallback。两项一同实测，未分别测量其影响。离线回归覆盖了取用后调用编号仍有效和错误管道无法取出结果。

8/22 时第三、四组资源挂载继续进行，第四组用时 106.53 秒。第 8435 帧的 HangDetector 后游戏继续前进。约 02:23:50 进入启动设置，保留当时选中的最低画质、全程辅助与默认飞行员。游戏随后识别已有账号，约 02:25:13 在主菜单中看到地球、自由飞行和活动。使用以下命令进行复测，切入后看到复位提示再执行第二个输入操作。

```bash
bash scripts/build-probe.sh
bash scripts/live-probe.sh toggle-vr
bash scripts/live-probe.sh center-vr
# 需要返回平面菜单时再次切换
bash scripts/live-probe.sh toggle-vr
```

* 游戏自行选择两视图，各一条 960×888、DXGI 格式 29 的颜色交换链，单投影层。未创建深度交换链。没有桌面 Steam 网页进程。
* 02:25:27.165 Direct v3 连接，宿主第 1 帧和第 900 帧的绘制时间分别为 02:25:27.648、02:26:44.219。899 个间隔共 76.571 秒，约 11.74 FPS。第 900 次 xrEndFrame 成功时已有 898 次新绘制。游戏侧最后一个采样点为 1050 帧、1048 次归还。02:26:53.201 断开，xrDestroyInstance 成功，回到平面菜单。
* VR 期间可用内存采样最低约 619 MiB，游戏换出约 4.5 GiB。低于飞行需要的 1.2 GiB 余量，未起飞。该轮未验证座舱、游戏四视图、深度插帧和佩戴时的游戏眼动。游戏退出时报告 SAVE_SAVE_GAME_PROCESS 和 GAME_WORLDMAP，退出码为 0，轻量宿主正常关闭。
* 本地证据在 build/direct-runs/ 下，包括 client-2.txt、msfs-game-host.txt、msfs-game-runtime.txt、webview-watch.txt 和 msfs-webview-vr.png。原始截图可能含游戏昵称，不纳入版本库。


## 2026-12-24 塞多纳静态驾驶舱

使用原有 `oryon-10x`，关闭额外的 FEX 计数器，平面和 VR 的 PrimaryScaling 分别为 0.70 和 0.75。第一次平面读档后，PICO 记录 GPU no-retire 并终止游戏。后续在 VR 主菜单直接读档，加载时先出现虚拟屏幕和跑道。等到游戏报告 `GAME_PLAY`，头显画面才进入驾驶舱。

10:23:28 至 10:23:36 的 SimConnect 采样确认相机为 2、VR 为 1、驻车为 1、运动模拟为 0。宿主在 10:23:23.668 至 10:23:45.707 期间的 `drawn` 从 965 增至 984，约 0.86 次新绘制/秒。`submitted` 包含重复画面，不能用作游戏帧率。切入座舱时可用内存最低为 400 MiB，未起飞。测试后恢复了原始画质和 SimConnect 配置。

见[复测步骤与场景校验](SEDONA.md)和[独立 FEX 对照结果](FEX_PRIVATE_EXEC.md)。本次座舱复测未比较两种 FEX 构建。


## 2026-12-24 宿主锁解耦、三缓冲深度层与四视图眼动空间落地

针对上午 `11.74 FPS` 主菜单与 `0.86 draws/s` 静态座舱的瓶颈画像，已完成以下端到端管线改造并部署至 B3110 实机验证基础链路：

1. **宿主 `:vr_process` 合成器解耦与深度提交**（`patches/winlatorxr/pico-quad-sr-depth.patch`）：
   * **解除 `g_lock` 阻塞**：`XrDirectBuildQuadLayers` 仅在持锁瞬间拷贝帧快照，OpenXR 交换链等待、GLES SGSR v1 绘制、深度纹理拷贝、原生栅栏导出及 `send_v3_release_conn` 全部移至锁外（由独立 `g_v3_send_lock` 串行化 socket 写回），避免容器侧提交线程被宿主 72 Hz 渲染相位卡死。
   * **3-ring AHB 交换链缓冲**（`WXR_DIRECT_V3_MAX_RING_SIZE = 3`，`--triple-ring` / `STRATOS_XR_TRIPLE_RING=1`）：将单条交换链 AHB 环形槽位从 2 扩展为 3，降低容器与合成器相位抖动耦合。
   * **OpenXR GLES 深度交换链与 PTW 透传**：新增 `ensure_v3_depth` 与 Y 轴翻转 `copy_v3_depth_view`，组装 `XrCompositionLayerDepthInfoKHR` 透传至 PICO Pampas PTW；若 `xrEndFrame` 拒绝深度层则当帧自动回退纯颜色提交。
   * **动态 Prime/Perf 绑核**（`tools/android/xr_prime_pin.c`、`scripts/build-pico.sh`）：`--quad-xr` 默认开启 `STRATOS_EXCLUSIVE_PRIME=1`，前缀匹配游戏构建 27379955 的 15 字节截断线程名 `"ACE: WinMain_Z "` 与 `ACE: Render`，请求 `0xc0` 返回 EINVAL 时分别尝试 CPU 5 和 CPU 4。亲和性不保证独占。[启动期探针和实测](DIRECT_BOOT_PROFILE.md#超大核和同步后端实测)记录了首次注册时机和线程实际驻留。
2. **容器 `stratos_xr` 运行时加固**（`bridge/wxr_direct_v3.h`、`bridge/stratos_xr_pe.c`、`bridge/stratos_xr_unix.c`）：
   * **Adreno Gen8 深度 AHB 实机能力探测**：修正 Android NDK `AHardwareBuffer` 深度格式常量（`D16=0x30`、`D24=0x31`、`D24_S8=0x32`、`D32F=0x33`、`D32F_S8=0x34`）并在 `op_bind_device` 启动 `16×16` 实时探测 `probe_depth_ahb_caps()`。B3110（Turnip Gen8 V37 + Adreno 840 Gralloc）实机测得 `caps=0xe`（`D32F=1, D24S8=1, D16=1, D32FS8=0`），`xrEnumerateSwapchainFormats` 据此自动过滤 Gralloc 不支持的 `DXGI_FORMAT_D32_FLOAT_S8X24_UINT`（`20`）并暴露 `D32_FLOAT`（`40`）、`D24_UNORM_S8_UINT`（`45`）、`D16_UNORM`（`55`）。
   * **完整 `XR_EXT_eye_gaze_interaction` ActionSpace 闭环**：补齐 `xrSuggestInteractionProfileBindings`、`xrCreateActionSpace`、`xrGetActionStatePose` 及带非零 `XrEyeGazeSampleTimeEXT` 的 `xrLocateSpace`，供开启 `FoveatedRendering 1` 后的 MSFS 2024 四视图（`XR_VARJO_quad_views`）读取眼动射线。
   * **2D 桌面镜像休眠**（`--sleep-2d-mirror` / `STRATOS_XR_SLEEP_MIRROR=1`）：`xrBeginSession` / `xrEndSession` 异步缩减与恢复容器侧 `AceApp` 2D 镜像窗口。
3. **B3110 真机基础验证与 `--10x` 预设排雷结论**：
   * **四视图 `hello_xr -g D3D12` 实测通过**：新 APK 与桥接下实测 **`73.98 FPS`**（`P50 13.46 ms`，`P95 14.35 ms`，`views=4`，`projections=2`，`acquire=1 release=1`，`released=2098`，`xrDestroyInstance success`）。
   * **排雷并从 `--10x` 默认预设剔除的高风险实验项（均保留为独立可选参数）**：
     1. `--spirv-cache`：Turnip Gen8 V41（2D 窗口实验）生成的 `vkd3d-spirv` 不可跨驱动用于 Turnip Gen8 V37 VR 容器（符合 [Phase 2 缓存约束](PHASE2.md)）。
     2. `--vfs-cache`：与 [目录查找实测](WINE_DIRECTORY_LOOKUP.md) 一致，开启 `STRATOS_VFS_CACHE=1` 后开始界面 UI 与 `Ctrl+Tab` OpenXR 会话均未激活，必须保持默认关闭。
     3. `UserCfg.opt` 版本 66 中 `VolumetricClouds` 与 `OffscreenTerrainPreCaching` 不可设为 `Enabled 0`（会导致 `LOADING_FULLCHAPTER` 世界章节阻塞），`scripts/vr_profile.py --quad-10x` 已修正为保持 `Enabled 1` + `Quality 0` 并启用 `FoveatedRendering 1`、`AntiAliasingVR TAA`、`PrimaryScalingVR 0.670000`。
     4. `--boot-video-freeze`、`--jsc-baseline`、`--arm64ec-middleware` 均保持默认关闭（`tools/middleware/zlib.def` 已扩充至 94 项含 `Z_PREFIX` `z_*` 导出，`aftermath_stub` 已补齐资源注册导出）。
   * **下一轮无干扰游戏 VR 复测命令**（设备已恢复原始 `UserCfg.opt` 与干净容器状态）：
     ```bash
     python3 -B scripts/vr_profile.py apply --quad-10x
     python3 -B scripts/xr_direct.py --game-webview --10x
     ```

## Direct 启动视频硬解

普通 `--game` 和 `--game-webview` 启动默认使用独立的 GStreamer 注册表。它只暴露高通 AVC 解码器、纯音频模块和指定的辅助插件。每轮在 xuser-4 下创建独立的 `hwavc.*` 目录，启动前校验插件和注册表。需要[硬解插件](../tools/media/gst-stratos.md)、[音频插件](../tools/media/audio-only/README.md)和[颜色转换模块](../tools/media/color-filter/README.md)。构建颜色转换模块时需提供脚本校验的 gst-plugins-base 1.26.1 源码归档。缺失依赖时启动前报错。正常播放不需要 `--boot-video-freeze`，后者仍是单独的冻结实验。

在启动视频播放期间，另开终端执行下列只读检查。使用 Android 进程号，首次输出前检查可能失败。

```sh
pid=$(adb shell -T ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {print $1}')
python3 -B scripts/xr_direct.py --verify-video "$pid"
```

退出码 0 要求同一进程的配置、插件映射、注册表审核、实际高通解码输出和 Adreno 颜色转换记录均通过。复测时检查同一进程的 `hardware_frames_reported` 是否持续增长。该计数来自视频解码器，与 OpenXR 绘制帧数分开记录。4K NV12 转 BGRA 的 GPU 路径仍有帧复制开销。

[Direct 启动视频的真机对照与 Perfetto 查询](DIRECT_VIDEO_PROFILE.md)
