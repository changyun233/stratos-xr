# Phase 1 真机记录与复现

[无桌面 CEF 复用 Xbox 会话并进入主菜单的最新真机验证](DIRECT_PICO.md#2026-12-24-无桌面-cef-的成功实测)使用独立容器 4 的已有会话。首次交互式登录仍需另行支持。

2026-12-21 在 PICO Space Pro（B3110，swan，Android 16 / PICO OS 6.3.3）的[独立测试容器](#pico-上的第二次独立测试)中完成 Steam 登录、Xbox 认证并进入 MSFS 2024 的 2D 主界面。头显内已确认自由飞行等菜单按钮和背景正常显示。下表记录默认轻量容器，该路径点击 Xbox 关联后仍停在 `Authentication in process`。尚未验证 Xbox 冷启动复用、自由飞行或原生立体 VR。

| 验证项 | 结果 |
| --- | --- |
| 头显部署时的 Linux Steam 源 | AppID 2537590，build 27142086，共 28,730 个文件，10,630,515,702 字节 |
| WinlatorXR | dawn-42，包名 `com.winlator.cmod`，与 `com.winlator` 分开安装。默认使用系统窗口，显式 VR 测试才使用 `:vr_process` |
| 容器 | Proton 11.0-2 ARM64EC WXR，内置 FEX 2609，游戏使用实验版 FEX 2610，Turnip Gen8 V37，DXVK 4ea31ab ARM64EC，VKD3D 3.0.1 已在本容器替换为 b5cecb26 + ROV 补丁，1280×720 |
| x64 自测 | Adreno 840，D3D12 FL 12_0 设备、直接队列、Fence 及设备状态检查通过。自测查询至 Shader Model 6.7，默认返回 6.0 |
| 内存 | DXGI 报告独立 4096 MiB、共享 5120 MiB。游戏进程映射了 `libmap_merge_shim.so`。系统拒绝读取 `vm.max_map_count` |
| OpenXR | `xrBeginSession` 成功。运行时公布 `XR_EXT_eye_gaze_interaction`、`XR_KHR_composition_layer_depth`，未公布 `XR_VARJO_quad_views` |
| Steam | 原版客户端 1769731672，AppID 2537590。客户端回报 `launch-client-error=0`、`launch-game-running=1`。没有运行桌面 CEF |
| 游戏 | 1.9.36.0。D3D12 交换链分配 3 张图像，窗口类名 AceApp，越过 BOOT_PRESSSTART 开始阶段的崩溃点并显示 Xbox Network 关联页 |

### 逐步定位

1. 直接运行时 SteamAPI_Init 失败，游戏退出码为 1。现在由 JavaSteam 在头显端申请 Steam Guard 扫码会话，交给 [Madeira Dock](https://github.com/125hz/madeira-dock/tree/8c98616a68c45857c1b0fd1bc58268249b3aa3aa) 及 Valve 客户端执行授权和 LaunchApp。未从 Linux 迁移登录凭据或替换游戏 DLL。
2. 游戏首次启动提示 Shader Model 6.7 不受支持。仅在 Steam 游戏快捷方式上设置 `VKD3D_SHADER_MODEL=6_7`。已实测运行一段 cs_6_7 DXIL 计算着色器并核对 16 个返回值。该结果不保证设备完整支持 SM 6.7。
3. 第 17 帧的 `FiberError` 出现在 ARM64EC 线程上下文处理阶段。使用 [Highball 的 FEX 补丁 0001 至 0017](https://github.com/gauthierpiarrette/highball-engine/tree/d9cc7a70291a0d1b12af54532e5b85d39a4cdff5/fex/patches) 及本项目的 [PE 补丁](../patches/arm64ec/) 后，当前线程的寄存器读写、异常送达和恢复通过独立 x64 自测。Wine 的地址范围检查采用同一版本的 [0042 补丁](https://github.com/gauthierpiarrette/highball-engine/tree/d9cc7a70291a0d1b12af54532e5b85d39a4cdff5/patches-arm64)。未改 Bionic Unixlib、wineserver 或跨进程接口。
4. 在第 388 和 466 帧，HangDetector 记录了 BOOT_INIT 停滞。主线程等在 CoherentUIGT，UI 线程占满一个核心。对该游戏启用 JavaScriptCore 解释器后到达 BOOT_PRESSSTART。第 1,088 帧曾发生 `purecall`，调用栈处于退出清理阶段，DXVK 在此之前报告视频共享纹理写入失败。二者的因果关系尚未证实。

5. 单独禁用媒体引擎或解码器都会导致游戏退出，已恢复两者。使用 Proton 固定的 [DXVK 4ea31ab](https://github.com/doitsujin/dxvk/tree/4ea31ab2500c3f4fb790c3c3b886112348ba32fe) 编译 ARM64EC 版 DXGI 和 D3D11。新版本保留游戏启动所需的 4096 / 5120 MiB 限额，已通过 D3D12 自测。共享纹理警告已消失，退出仍能复现。
6. 在 V37 上关闭快速启动时，游戏运行 44.06 秒，报告第 2,189 帧。Wine 的日志和崩溃报告对应到 `vkCreateGraphicsPipelines` 的 Unix 调用。真机采样将执行位置定位在 `libvulkan_freedreno.so`，V37 的相对虚拟地址为 `0xa8fbb4`。它触发 `0xc0000005`，Wine 调用 ExitProcess(3)，卸载阶段才出现 `purecall`。在 V37 上关闭图形管线库与描述符缓冲，或分别调整 IR3 浮点、预取和前导指令优化，均未消除该故障。
7. 单独测试了同一作者的 Turnip Gen8 V41 和 V41 patched。V41 通过设备自测，两版都在游戏播放开场视频数秒后中止。日志显示相同的片元着色器标识与 `pixel_interlock_ordered: true`。Wine 报出的 `0x80000101` 对应 SIGABRT。之后切回 V37。
8. 关闭 `VK_EXT_fragment_shader_interlock` 并指定 `VKD3D_FEATURE_LEVEL=12_0`，自测报告 `rasterizerOrderedViews=0`，游戏却无法创建设备，返回 `0x80070057`。Winlator 选择的 `12_1` 在原版 VKD3D 中会强行设置 `ROVsSupported=TRUE`。在 [Proton 固定的 VKD3D](https://github.com/HansKristian-Work/vkd3d-proton/tree/b5cecb26d2854208bb63d221357095168710c516) 上应用 [ROV 补丁](../patches/vkd3d-proton/turnip-rov.patch)，仅在显式关闭该扩展时保留实际查询值。此组合用于启动诊断，不代表硬件符合完整的 12_1 规范。未替换游戏文件或着色器。
9. V37 配合新库时，虚拟屏的 1280×720 交换链与 `AceApp` 窗口均创建成功。自测仍返回 `rasterizerOrderedViews=0`、`quadVote=pass`。在加载媒体引擎后继续运行数分钟，头显显示 Xbox Network 账号关联页。成功这一轮使用 `FEX_MULTIBLOCK=1`、`-FastLaunch` 和 `--debug-session`。部分尝试仍可能在 Steam 交接时退出，或在进入 D3D12 之前遇到 Wine `LoadLibraryW` 入口处的 `0xc0000005`。

OpenXR 结果来自宿主虚拟屏。眼动权限、眼动采样、深度合成与四视图均未验证。本轮未涉及跨驱动图像传输。进入第二阶段后先用 `hello_xr -g D3D12` 验证 AHB 和同步 fd 的链路。

### Xbox 登录排查

以下为默认轻量路径的测试结果。

Steam Guard 扫码完成后，Steam 能启动游戏。Xbox Network 的账号关联另需微软登录。点击后没有出现登录窗口或进度数字，游戏主窗口仍在前台。

| 检查 | 真机结果与限制 |
| --- | --- |
| 同步和渲染 | 临时关闭 ESYNC、FSYNC 导致共享纹理报错，背景变黑。恢复两者后背景恢复，认证仍转圈。保持原同步设置。 |
| HTTPS | 在应用内用 WinHTTP 匿名请求 Live、Xbox 和 XSTS 的根路径，三者均返回 HTTP 404。此测试仅证明 TLS 连接能收到响应，不能判断登录是否成功。 |
| 游戏网络 | 临时给 Wine 的 WinHTTP、WinINet 加入分类日志，观察到 Xbox 和 PlayFab 返回 200。未在这两条路径观察到点击后的微软登录请求。游戏也加载了其他网络库。该诊断不覆盖所有连接。 |
| 外部浏览器 | 两次实测均收到 Wine `ShellExecuteW` 发出的保留地址。用户再次点关联时，PICO 浏览器没有打开，未观察到登录网址送达入口。 |
| 内嵌网页 | 此版本的 `Popup_SteamPage` 关联按钮发送 `EVENT_BUTTON_POPUP_OPEN_XAL_SIGNIN_UI`。游戏包含 `SteamHTMLSurface`、`SteamHTMLBitmap` 引用。独立进程中 Steam API 初始化成功，但 `ISteamHTMLSurface::Init` 返回失败。尚未直接确认游戏点击事件调用了该接口。 |

[Valve 的 ISteamHTMLSurface 文档](https://partner.steamgames.com/doc/api/ISteamHTMLSurface)说明内嵌网页使用 Chromium Embedded Framework。项目按 AGENTS.md 第 5.4 节不部署桌面 Steam CEF。内嵌网页初始化失败是待验证的原因。不要在运行游戏时另起同一 AppID 的 Steam API 测试进程。实测该进程退出后，客户端误报游戏结束，Dock 随即退出。本次已移除这个临时工具并重新启动游戏。

仅在专用 `StratosSteam.desktop` 上启用 [浏览器入口](../tools/android/StratosBrowser.java)。它仅接收本机 Wine 的 `OPEN_URL` 请求，经 [网址检查](../tools/android/StratosLoginUri.java) 后交给指定 PICO 浏览器。入口不记录网址、不读取剪贴板，也不处理微软登录回调。它不能替代游戏内网页。

可选的 [网络诊断补丁](../patches/wine/) 适用于 Proton Wine `957ac7cfa4f533fe995b3cccdddf9646b25f16f0`，仅在 `stratoshttp` 通道输出预定义的服务类别和状态。常规构建不应用这些补丁。设备已恢复原版 WinHTTP 和 WinINet。不要打开完整的网络跟踪或导出登录请求。

#### Linux 主机 Xbox 登录对照

2026-12-21 在主机启动时，Steam 将 MSFS 2024 更新到 build 27379955（1.9.37.0）。头显保留 build 27142086（1.9.36.0）。主机使用 CachyOS Proton 11.0-20261204 native 和本机 Steam。原前缀经 Steam 启动，越过认证并到达带“开始”按钮的画面。未退出 Xbox、解除关联或复制登录凭据。

随后用同一游戏目录、同一 Proton 及 `-FastLaunch` 分别在新前缀和原前缀复测。Linux Proton 的 `lsteamclient` 支持 `WINEDEBUG=-all,trace+steamclient`。测试通过管道实时筛选 `ISteamHTMLSurface_STEAMHTMLSURFACE_INTERFACE_VERSION_005_*` 方法名，未保存原始跟踪或登录地址。以下次数是方法日志的计数，不能从中读取返回值。

| 环境 | 游戏调用 | Steam 网页和游戏画面 |
| --- | --- | --- |
| 新前缀，未登录 Xbox | 两次 `Init`，一次 `CreateBrowser`，随后有 `SetKeyFocus`、`SetSize`、一次 `LoadURL` 和一次 `AllowStartRequest` | Steam 记录 Xbox 欢迎页的 `FirstPaint`，距创建约 1.34 秒。画面显示内嵌弹窗和 `Authentication in progress (8/22)`。未提交登录。关闭窗口后出现 `RemoveBrowser`，游戏在退出阶段生成崩溃报告，退出码 3。 |
| 原前缀，保留 Xbox 会话 | 同样两次 `Init`、一次 `CreateBrowser`、`SetKeyFocus`、`SetSize`，约一秒后 `RemoveBrowser`，未见 `LoadURL` 或 `AllowStartRequest` | 再次通过认证、加载世界数据并到达“开始”画面。退出时调用 `Shutdown`，退出码 0。 |

原主机此前关联时的 Steam 网页日志也记录了 `login.live.com` 和 `sisu.xboxlive.com`。独立 Proton 前缀可以隔离本地 Xbox 会话，同一 Steam 账号的云存档仍会同步。本次两轮复测后均观察到配置上传。勿把新前缀当作云存档的隔离环境。

**结论**　主机首次认证使用 Steam 内嵌网页。已登录时同样会创建浏览器，尚未验证省去浏览器后能否自动登录。头显使用 Windows Steam 客户端，不能用 Linux `lsteamclient` 的跟踪代替真机调用证据。下一步应在头显游戏进程内检查 `Init`、`CreateBrowser`、`HTML_BrowserReady_t` 和首帧回调 `HTML_NeedsPaint_t`，分别确认初始化、创建和绘制。只打开外部浏览器无法提供这些回调。保留无桌面 CEF 的默认路径，另行评估能提供该接口的渲染方案。

#### PICO 上的临时桌面 Steam 对照

本次得到单独授权，在独立的 Wine 目录内测试官方桌面 Steam。保留了原有运行库和游戏目录，另行复制游戏文件。测试不改变默认构建或启动路径。

- 64 位 Steam 客户端版本为 `1797451042`。客户端完成更新和校验，启动网页辅助进程，`steamui_html.txt` 收到 `CreateResponse`。浏览器主线程随后退出，剩余 GPU、网络和存储进程未能显示登录页。单看辅助进程数或线程退出码 0 会误判为成功。
- 对比了 FEX 2609 和 2610、同步模式、CEF GPU 加速和独立授权的临时 CEF 沙箱设置。以上试验均未解决问题。仅在网页进程禁用 DXGI 和 D3D 后，GPU 子进程出现 `0x80000003`，随即撤销该设置。
- 针对原版 `ntdll.so` 开启 `err+virtual` 后捕获 `virtual_setup_exception stack overflow`。当时 `ntdll.dll` 的相对地址 `0xca460` 对应 `prepare_exception_arm64ec` 的函数入口。独立 Wine 加载器试验将主线程栈从 1 MiB 扩至 8 MiB，日志证实栈上界相应提高，但仍在同一位置耗尽。此处是异常处理失败的位置，尚不能确定最初触发异常的调用。已撤回栈空间改动。
- 32 位 Steam 客户端版本为 `1769731672`。日志记录了 `cef.win7` 网页进程启动和 `CreateResponse`，在软件绘制测试中同样报告主线程栈溢出。强制使用 GPU 并关闭透明背景时，测试会话在收到创建回执后退出，未确认这次退出与栈溢出原因相同。

两条桌面路径均未到达可扫码的 Steam 登录页，因此没有在桌面 CEF 会话下完成 Steam 登录或测试游戏内的 Xbox 关联，仍无法确认 Xbox 卡点是否由网页接口引起。本次未修改 Valve 或游戏二进制。

已恢复原 Proton、Wine 目录和无桌面 CEF 的快捷方式。已核对七个运行库文件、Bionic `ntdll.so`、V37 驱动和原游戏构建标记，并移除了临时环境、诊断库和沙箱测试参数。默认启动方式仍见下文。

#### PICO 上的第二次独立测试

经用户临时授权复测。原容器 3 保留 build 27142086。容器 4 使用单独的空白 Wine 前缀，复用了已测试的 Windows 运行库，另外部署主机更新后的 build 27379955（28,746 个文件，10,668,526,350 字节）。带有 `.stratos-ui-test` 标记的目录不参与常规安装脚本的容器选择。

- 从 ADB 的 `run-as` 环境单独启动 Steam 会在 `PlatformSocketsInit` 遇到 10022。Wine 在四次 `SIO_GET_EXTENSION_FUNCTION_POINTER` 的完成操作中均返回 `0xc000011f`。当时进程只打开了 203 个文件描述符，上限为 32,768。Wine 的 `server_get_unix_fd` 接收描述符失败也能返回这个状态。改由 Winlator 内的应用进程启动客户端后，此错误消失。
- 64 位 Steam 1797451042 在容器 4 完成客户端校验。使用 FEX 2610、TSO、向量 TSO、内存复制 TSO 和多块编译，禁用磁盘代码缓存。Steam 采用软件网页绘制，关闭网页崩溃报告和网页挂起超时，未向客户端传入关闭沙箱的参数。与首轮不同的条件有多项，尚未确定是哪项消除了网页进程退出问题。
- 登录窗口为 700×440。本人通过 Steam Guard 扫码后，客户端于 17:47:31 返回 `LogOnResponse OK`。云同步完成后重启独立容器，17:50:04 再次返回 `LogOnResponse OK`，无需扫码。这里验证了官方桌面 Steam 的“记住我”。轻量 JavaSteam 路径的 Keystore 存储与桌面会话相互独立。
- 用户在 Steam 中接受游戏许可协议后，启动任务通过 `ShowEula`、VC++ 安装和 `CreatingProcess`。第一次创建 DirectX 12 设备时报 `0x80070057`。新前缀中的六个运行库与原容器相同，但缺少 Wine 的图形 DLL 优先级设置，自测的 `CreateDXGIFactory1` 也返回 `0x887A0004`。
- 仅对 `FlightSimulator2024.exe` 和 `StratosSM67.exe` 的 `HKCU\Software\Wine\AppDefaults\<程序名>\DllOverrides` 设置 `dxgi`、`d3d11`、`d3d12`、`d3d12core`、`d3dcompiler_47` 为 `native,builtin`。保持网页进程原有设置。自测恢复到 4096/5120 MiB、设备创建成功、`rasterizerOrderedViews=0`、`shaderModelUpTo6_7=0x67`、`quadVote=pass`。
- 临时客户端使用 `-silent -nofriendsui -nochatui -cef-disable-gpu -cef-disable-gpu-compositing -cef-disable-hang-timeouts -cef-disable-js-logging -cef-disable-breakpad -disable-winh264 -nocrashdialog -language english -applaunch 2537590 -FastLaunch`。游戏打开 1280×720 的 `AceApp`，Steam 记录 Xbox 网页加载完成，头显内可见微软登录框。覆盖安装键盘版 APK 后，18:13:01 再次收到 `LogOnResponse OK`，无需重新扫码。桌面 CEF 没有打包进 APK。
- 覆盖安装后，Steam 的前两次 `LaunchApp` 都返回 `Completed`，游戏却在约 42 秒后以 `0xc0000005` 退出。图形自测仍通过。第三次在同一会话重试，18:17:02 创建进程，18:18:10 出现网页首帧，18:18:18 记录 Xbox 页面加载完成。不能单靠 Steam 的启动回执判断游戏状态。

#### 在虚拟屏使用 PICO 系统键盘

先用手柄点选游戏里的输入框，按住右摇杆约一秒，选择菜单第一项 **PICO 键盘**。原有的 **Winlator 键盘** 仍可使用。仅在 Space Pro 的 XR 模式下启用[菜单补丁](../patches/winlatorxr/pico-ime.patch)和[输入连接](../tools/android/StratosTouchpad.java)。系统输入法按敏感字段处理，输入转为本地 X11 键盘事件。不读取剪贴板，不保存输入内容。优先使用英文键盘，字符范围取决于 Android 虚拟键盘和 X11 键位映射。

真机在菜单调用后报告 `mCurId=com.bytedance.pico.inputmethod/.PicoIME`、`mInputShown=true`、`mInputViewStarted=true`，连接目标为 `StratosTouchpad`。用户确认可用 PICO 键盘输入并在微软页面登录。系统会拦截 `KEYCODE_SYM` 并打开输入法选择器，使用菜单即可。覆盖更新前的同签名 APK 备份为 `build/net/stratos-before-ime.apk`。

#### 首次登录后的加载

18:24:55 微软页面完成加载，用户确认登录窗口自行关闭。随后游戏创建了 `Packages` 和 `ROLLINGCACHE.CCC`。后者的逻辑长度为 16 GiB，实际占用按需增长。头显一度仍显示 Authentication 0%、黑色背景和 0 FPS。18:27 游戏记录了 `HangDetector`，帧计数 10053。随后同一进程的报告陆续更新到 10502、18146、18771 和 20496 帧。流式内容目录开始出现飞机、机场和活动等资源。

Winlator 的 `XrFpsOverlay` 统计前台 X11 窗口重绘，超过两秒没有新样本会显示 0。游戏的 `FrameCount` 是写出报告时的累计帧数。二者都不能单独证明当前画面、登录或世界加载已经完成。

- 18:36:45 创建了 1232 个流式资源目录，18:37:35 资源挂载记录结束，最后一组命令耗时约 695 秒。进度显示一度保持 0%，而 `Packages/StreamedPackages` 实际占用持续增加。遇到这种情况先观察一段时间，避免在内容写入途中反复重启。
- 在同一进程中最小化并恢复 `AceApp`，再用 Alt+Enter 切换窗口模式。VKD3D 先记录 1280×693 重新分配，之后还出现 1280×664 和三张交换链图像。不能仅据此判断切换窗口是恢复出帧的原因。
- 18:41:40 记录 `LOADING_FULLCHAPTER` 和第 33833 帧，用户听到背景音乐。18:43 左右用户在头显中看到主界面按钮，背景仍黑。游戏写入 `GlobalFlowLevelState_G::LastFrameInState`，第 34555 帧。首次登录窗口关闭至出现按钮约 18 分钟。同一次运行中用户随后确认能看到自由飞行等菜单按钮，背景也恢复了。整个游戏运行在头显端，主机没有串流画面。
- 采用 Low 预设，首次加载期间系统可用内存曾跌至约 50 MiB。DXGI 适配器报告的 4096/5120 MiB 限额与实时可用预算不同。第 34555 帧报告中的 `VideoMemoryBudget` 约为 608 MiB。尚未达到飞行验证要求的可用内存余量。

## PICO 系统窗口

新构建的 StratosXR 快捷方式默认写入 `stratosWindow=1`。Winlator 快捷方式、Steam Guard 完成后的交接和命令行探针都使用普通的 `XServerDisplayActivity`。PICO 系统控制窗口的位置和大小。窗口内的触摸按客户区位置映射，缩放时由 TouchpadView 重新计算坐标。显式 `--vr-test` 仍走独立的 Pico Activity。两种方式在启动时选定，不支持在同一游戏进程中把这个系统窗口切换到独占 VR。

1. 先点游戏里的输入框，再点窗口右侧的键盘按钮。长按按钮可以将它移到另一侧。
2. 从 Winlator 菜单选择「PICO 键盘」也能打开系统输入法。输入只转成来宾键盘事件，支持的字符取决于 Android 虚拟键盘映射。
3. 在真机上，系统窗口大小为 1920×1080，游戏窗口为 1280×720。用户确认可移动、可见系统环境和按钮。测试点击按钮后，`dumpsys input_method` 显示 `PicoIME` 和 `mInputShown=true`，收起后为 false。此轮 Steam 自动登录，没有再次输入微软凭据。

如果系统键盘已弹出，但游戏接收不到输入，执行 `./scripts/live-probe.sh window` 查看来宾窗口。若返回 `desktop=shell` 和 `inputDesktop=default`，可执行 `./scripts/live-probe.sh focus`。此工具由 `./scripts/build-probe.sh` 构建，仅在找到可响应的 MSFS 窗口时切换 Wine 桌面并恢复窗口焦点，不发送按键。复查应显示 `inputDesktop=shell`。这个检查只能验证输入目标，不能判断游戏是否加载完成。

### 无线 ADB 和空间截图

主机用 [PICO CLI](https://developer.picoxr.com/document/pico-cli/quickstart-common/) 1.0.0，已在 Linux x86_64 上验证。可安装到用户目录 `npm install --global --prefix "$HOME/.local" @picoxr/pico-cli@1.0.0`。USB 与无线同时连接时，以下命令用 `ANDROID_SERIAL` 明确指定无线目标。仅在可信局域网调试。

```bash
# 先用 USB 序列号查头显当前地址，替换下文的 <headset-ip>。
adb -s "$serial" shell ip -4 addr show wlan0
adb -s "$serial" tcpip 5555
export ANDROID_SERIAL='<headset-ip>:5555'
adb connect "$ANDROID_SERIAL"
adb -s "$ANDROID_SERIAL" shell getprop ro.product.model

# 空间截图可能包含周围环境。仅在需要时采集，保存在被 Git 忽略的目录。
umask 077
mkdir -p build/pico-tools
pico-cli capture screenshot --spatial --device "$ANDROID_SERIAL" --size 1920x1080 \
    --out "build/pico-tools/view-$(date +%s).png"
```

本机在 PICO OS 6.3.3 上调用 Android `screencap` 失败，指定 Winlator 的 `--layer-id` 返回 -1010。使用[官方空间截图命令](https://developer.picoxr.com/document/pico-cli/command-reference/)后能直接看到游戏内的 Continue / Safe Mode 提示。测试结束且已接回 USB 时，`adb -s "$ANDROID_SERIAL" usb` 可以将 adbd 切回 USB 模式。

上轮异常退出后，启动视频上可能有一个由游戏绘制的选择框。`window` 返回 `dialogs=0` 时仍可能看到它。普通启动要选 **Continue**。若光标隐藏，先检查 Wine 焦点，再移动鼠标，确认 Continue 高亮后再点击。此次真机测试中，直接触摸能把 Wine 指针移到正确位置，但游戏直到收到相对鼠标移动才显示光标和按钮高亮。空间截图随头部姿态变化，不要直接复用像素坐标。

### 独立窗口容器的文件页共享

仅供已经装有桌面客户端、获准使用该客户端的独立窗口测试容器 4 使用。正常 APK、轻量启动器与 VR 配置不依赖它。脚本不安装或启动客户端。先正常退出测试客户端和容器。用本项目的 Android NDK 编译，在本机用 `ANDROID_SERIAL` 选定调试头显。

```bash
./scripts/window_pages.py build    # 只在主机编译
./scripts/window_pages.py enable   # 编译并更新 StratosUITest.desktop
./scripts/window_pages.py disable  # 移除新增环境选项，保留磁盘缓存
```

脚本要求 `.stratos-ui-test`、`stratosWindow=1` 和 `mapMergeShim=1`，更新前将原快捷方式保存在该容器私有目录的 `.window-pages.*/saved.desktop`。保留原有共享内存、输入和映射合并库，拒绝替换未知的预加载列表。Android 安装 APK 时可能更改原生库路径。更新 APK 前先禁用这个实验，更新后重新启用。若重新生成过测试快捷方式，也需重新启用。

此版本只处理实测的 64 位 `libcef.dll` 三段大块读取。在 Wine 读取完成后，按 4 KiB 整页逐字节比对原数据。符合条件的整页改用文件支持的私有映射，进程写入时只复制修改的页。末尾不满一页的部分保留在原缓冲区。只读副本在容器的 `C:\stratos-xr\pe-pages`，约占 207 MiB 磁盘。文件长度或内容不匹配时沿用 Wine 的读取结果。库升级后不能假定仍会匹配。不要导出缓存或把它加入版本库。

### 独立窗口容器的 FEX 转译复用

真机挂载耗时高于基线，仅供复现实验。适用于上文的独立容器 4，需有已准备好的 `build/fibers/current`、相同的原始 ARM64EC 转译库、启用文件页共享的窗口快捷方式和标准 `fex-window.json`。只修改独立容器内的 `windows/system32/libarm64ecfex.dll`。不替换通用构建，不改游戏、客户端、NTDLL、系统驱动或现有快捷方式。

[转译缓存补丁](../patches/fex/window-debug-buffer.patch)默认关闭。使用时，同一线程退出调试状态会回到当前共享代码区，并最多保留一个私有代码区。重新启用时仅当有效的执行断点、数据断点及其属性全部匹配才可复用。切换时仍清理线程查找表和调用返回缓存。私有代码区始终参加 Windows 的代码失效处理。其他线程不能复用其中的代码。

先退出容器，使用 `ANDROID_SERIAL` 选择调试头显。两次自测分别启动普通窗口，每次等测试通过后关闭空闲的 Winlator 再执行下一条设备命令。自测只操作自身线程。安装会校验原库摘要，在容器私有目录 `.window-fex` 保留备份。

```bash
./scripts/build-probe.sh
./scripts/build-window-fex.sh
./scripts/window_fex.py install
./scripts/window_fex.py probe-off
./scripts/window_fex.py probe-on
./scripts/window_fex.py reuse
```

两次自测应各返回 128 次单步异常和 576 次调用。最后一条命令仅创建 `StratosReuse.desktop` 及 `C:\stratos-xr\fex-reuse.json`。该快捷方式对游戏单独设置 `ReuseDebugBuffer=1`，保留 500 条指令的上限并使用独立缓存目录 `fex-reuse`。不要用它替代轻量容器的启动入口。实验结束后正常退出，执行 `./scripts/window_fex.py restore` 恢复原始库，再用 `StratosUITest.desktop`。恢复只在当前库及备份均与记录的摘要匹配时进行。更新 APK 前停用实验并收起依赖旧 APK 路径的试验快捷方式。

### Wine ARM64EC 的 FEX 文件映射

适用范围和原库校验同上一节。先恢复标准库再做对照，不叠加两种补丁。[只读映射补丁](../patches/fex/arm64ec-foz-view.patch)适用于缺少 FEX Unixlib 的 Wine。仅在启用 `DiskCacheFileMapping` 时映射已有数据文件的前缀，不映射索引。映射不包含执行权限。新写入的内容、跨边界的读取和映射失败都走原来的按偏移读取。文件上限包括数据记录头，在写锁内按实际长度复核，无映射时也生效。索引文件单独计量。

```bash
./scripts/build-probe.sh
./scripts/build-window-fex.sh view
./scripts/window_fex.py install-view
./scripts/window_fex.py probe-view
./scripts/window_fex.py probe-view
./scripts/window_fex.py probe-limit
./scripts/window_fex.py view
```

每次自测结束后退出空闲容器。两次映射自测使用 `view-test`，数据文件上限为 65536 字节。首次空目录不应有映射，复测应至少有一段只读映射。`probe-limit` 使用单独的 `limit-test`，关闭映射并把上限缩至 4096 字节。最后一条命令首次复制原有 `fex-msfs` 到独立的 `fex-view`，再次执行时沿用副本。使用新建的 `StratosView.desktop` 启动普通窗口，保持 MaxInst 为 500。实验结束关闭容器后运行 `./scripts/window_fex.py restore`。另可在原库上运行 `./scripts/window_fex.py compact` 单独生成上限为 128 的游戏对照配置，客户端保留 500。

### 游戏代码缓存试验

在已按本文配置好的轻量容器中，使用更新的 APK 和 FEX 2610 执行以下命令。此选项只改变转译缓存，不改变该容器的 Xbox 登录支持。

```bash
./scripts/steam-qr.py --launch --fex-cache
./scripts/live-probe.sh progress
./scripts/vfs_times.py
```

FEX 先应用进程配置，再应用环境变量。仅当普通窗口明确选择 [fex-window.json](../configs/fex-window.json) 时，启动器移除覆盖应用配置的 `FEX_DISKCACHE`。配置只为 `FlightSimulator2024.exe` 开启缓存，保留 TSO 和原有图形内存上限。代码数据写入容器私有的 `C:\stratos-xr\fex-msfs\`，数据文件上限为 1 GiB，索引另计。省略 `--fex-cache` 重新启动即可回到关闭状态，已有缓存保留。

性能试验使用已获临时授权且已登录的独立测试容器。普通构建和上面的命令均不安装桌面网页客户端。比对主机和头显时，先确认本次进程已经重写 `VFSTimings.csv`，再等待两边的完整命令组数一致。详细数据见[实测报告](../perfetto_analysis_report.md#系统窗口和-fex-缓存)。

## 构建

需要 Linux、Git、GNU tar、rsync、patch、curl、unzip、Python 3.9+、ADB、JDK 17 和 Android SDK。此机使用 Android 34、Build Tools 35.0.0、NDK 27.0.12077973、CMake 3.22.1。脚本优先使用本地 `build/android-sdk`，也可用已有的 `ANDROID_HOME`。自测需要 x86_64-w64-mingw32-gcc，或 Clang + LLD 配合 `MINGW_SYSROOT` 指向含 include 和 lib 的 x86_64 MinGW 目录。

```bash
./scripts/sync-submodules.sh --base --with-vkd3d-build --with-wine --with-dxvk
./scripts/build-pico.sh
./scripts/build-probe.sh
./scripts/build-steam.sh
./scripts/build-arm64ec.sh
./scripts/build-dxvk.sh
./scripts/build-vkd3d.sh
python3 -B -m unittest discover -s tests -v
mkdir -p build/net/classes
javac -d build/net/classes tools/android/StratosLoginUri.java tests/StratosLoginUriTest.java
java -cp build/net/classes com.winlator.cmod.StratosLoginUriTest
```

Steam 扫码窗口需要 Python Tk。交叉编译需要 CMake、Ninja、Meson、glslang、Autoconf、Flex、Bison、Perl、GCC 和 G++。构建脚本会下载固定版本的 LLVM-MinGW、FEX 和 Highball。

构建脚本在 `build/wxr` 中应用 [Space Pro 补丁](../patches/winlatorxr/space-pro.patch)，按上游说明下载并核对 dawn-42 发行包，仅取缺少的 imagefs 和两个 Proton 9 资源。两个 Git 子模块保持原提交。调试 APK 与本地测试程序位于 `build/`，不提交游戏和运行时二进制。

## 首次安装与运行

若设备已有其他来源的 `com.winlator.cmod`，先确认签名和容器归属。不要卸载已有安装来解决签名冲突。以下命令适用于单台设备，连接多台时给 adb 加 `-s SERIAL`，给 phase1.py 加 `--serial SERIAL`。

```bash
adb install --no-incremental build/wxr/app/build/outputs/apk/debug/app-debug.apk
adb shell am start -W -n com.winlator.cmod/.MainActivity
./scripts/phase1.py source
./scripts/phase1.py status
./scripts/phase1.py stage
./scripts/phase1.py probe
```

首次安装后等待约一分钟，让 APK 解包并创建容器。脚本按 Proton 版本选择唯一匹配的容器，打印的 ID 可以不是 3。Space Pro 首次创建的 Proton 11 容器会使用专用配置。脚本不会改写既有容器的驱动选择。

- 默认从 `~/.steam/steam/steamapps` 读取清单。其他 Steam 库可给 `source` 和 `stage` 加 `--steamapps /path/to/steamapps`。
- `stage` 通过 `run-as` 写入调试版私有 C 盘的 `stratos-xr/MSFS2024`。排除桌面着色器缓存和 ClockSkew.json。USB 中断后从完成的批次续传。相同构建可重跑，遇到不同版本或未知目录则停止。检查源目录总字节数、传输文件数及三个关键文件的大小，不逐文件计算校验和。
- `probe` 会重置本次自测输出。脚本按游戏和自测程序分别写入 FEX AppConfig，并在快捷方式中指定 DXVK 限额、缓存目录和映射合并。只有新的 `probe.txt` 写出 `result=pass` 才算自测成功。若头显进入系统 Dock，Wine 会暂停。

结束每次自测的虚拟屏会话再执行下一条命令。已有活跃会话时脚本会停止。以下安装只适用于项目独占的调试 APK，Wine 的 PE 文件会同时影响该 APK 中使用同一版本 Proton 的容器。脚本要求只有一个匹配的 Proton 容器，校验已知原始 DLL，并在应用私有目录备份。

```bash
serial=$(adb get-serialno)
./scripts/steam.py probe --serial "$serial"
./scripts/arm64ec.py test --dxvk --vkd3d --serial "$serial"
./scripts/steam-qr.py --serial "$serial" --launch
```

- 首次启动需主机 Steam 库含 MSFS 清单、Steamworks 共享清单及 VC++ 2022 的共享 depot 228989。只拷贝所需文件。启动时优先核对容器 Steam 清单与头显构建标记。两者一致时，主机自动更新不影响头显重启。容器缺少清单时才从匹配构建的主机清单生成。游戏目录通过库内符号链接复用。
- Linux 桌面的扫码窗口显示头显端的短时挑战。请本人用 Steam Guard 扫码。不要保存或转发二维码。应用私有目录中的一次性交接文件由启动器读取后删除。可选的 `--debug-session` 开启 Wine 和网络诊断。
- 轻量启动器使用 [Android Keystore](https://developer.android.com/privacy-and-security/keystore) 中按容器生成的 AES 密钥，以 GCM 加密 Steam 会话并存放在应用的非备份目录。后续启动需要有效的一次性私有请求，Steam 客户端仍会验证登录和游戏许可。密钥不可用时不保存明文，新登录仍可用一次。会话过期后重新扫码。如果 Steam 提前撤销授权，可运行 `./scripts/steam-qr.py --launch --fresh-login` 重新授权。关闭容器后执行 `./scripts/steam.py forget` 删除此轻量启动器的本地会话与密钥。桌面 Steam 的“记住我”和游戏内 Xbox 会话由各自的客户端管理。
- 正常重启只需最后一条命令。关闭容器后，可用 `./scripts/arm64ec.py restore --serial "$serial"` 恢复原版 PE 库。`phase1.py launch --diagnostics` 只适用于复现没有客户端会话的早期故障。

本机窗口版更新前的同签名调试 APK 保存在 `build/window/b8e1cdb.apk`，SHA-256 与更新前设备上的 APK 一致。关闭游戏和容器后执行 `adb install -r --no-incremental build/window/b8e1cdb.apk` 可回退 APK，保留容器。旧版登录入口更新前的备份仍在 `build/net/stratos-before-browser.apk`。这些备份仅在本地构建目录中。

默认轻量路径目前验证到 Xbox Network 关联页。成功进入主菜单的是上文中的独立测试容器，登录由账号持有人在头显内完成。未验证关闭桌面 CEF 后能否沿用既有 Xbox 会话。

### 可选的 V41 真机试验

```bash
./scripts/phase1.py probe --turnip-v41
./scripts/steam-qr.py --launch --turnip-v41
```

此选项仅在指定的快捷方式上选用 [StevenMXZ Turnip Gen8 V41](https://github.com/StevenMXZ/Adreno-Tools-Drivers/releases/tag/v27-r4)。脚本固定下载包的 SHA-256，单独安装到应用私有的 `stratos-Turnip_Gen8_V41` 目录。同一发布中的补丁版使用互斥选项 `--turnip-v41-patched`，文件单独保存在 `stratos-Turnip_Gen8_V41_patched`。默认配置仍选 V37，原件外另有 `xuser-<id>/.stratos-arm64ec/turnip-v37/` 备份。不带这两个选项启动即可重新生成使用 V37 的快捷方式。宿主 OpenXR 始终使用 PICO 系统驱动。

### 运行状态

```bash
./scripts/phase1.py status
./scripts/steam.py status
./scripts/live-probe.sh progress
./scripts/live-probe.sh window
./scripts/live-probe.sh sm67
```

若要记录本次启动，游戏进程创建后运行以下命令。命令以 5 秒为采样间隔，只跟踪当前进程。游戏退出或按 Ctrl+C 时停止。无线断线后可重新执行，使用新的输出文件。

```bash
mkdir -p build/window
./scripts/live-probe.sh watch | tee "build/window/boot-$(date +%s).txt"
```

输出为以空格分隔的数值。内存单位为 MiB，分别列出系统可用内存、剩余交换空间，以及游戏和 Steam 客户端进程的匿名常驻内存与换出量。两者相加也不等于物理内存占用。共享库和 GPU 分配没有计入匿名常驻内存。无数据或只有旧报告时显示 `-`。若系统因内存压力关闭应用，主机仍保留已收到的样本。可用 `adb shell dumpsys activity exit-info com.winlator.cmod` 核对相应时间的退出原因。

`progress` 只读当前活跃容器，无需启动额外的 Wine 客户端。它会跳过进程启动前写入的报告。对照进程运行秒数、主线程累计 CPU 时间与可运行状态下的等待时间，可以区分执行和等待调度。VFS 行给出已完成组数、最后一组的耗时和结束时的游戏时钟。文件年龄表示距离上次写入的秒数。加载视频正常播放时，游戏报告也可能几分钟不更新，不能用报告的第 0 帧判定黑屏。

`watch` 末两列和 `progress` 均报告 Android 调度组和主线程可用 CPU。若加载时系统 Dock 或启动器取得焦点，可单独执行一次 `./scripts/live-probe.sh foreground`。它只请求恢复唯一处于活动状态的游戏宿主任务，遇到其他应用或系统对话框会停止。不调整 CPU 亲和性，不模拟点击。另一个命令 `focus` 用于 Wine 内部的游戏窗口。

`window` 和 `sm67` 需等待游戏已创建交换链。`window` 对可见的 `AceApp` 发送一次 `WM_NULL`，最多等待两秒，可判断消息循环是否响应。自测结果和日志保存在容器的 `C:\stratos-xr`。勿公开完整报告、账号文件或 Wine 日志。

用 `./scripts/steam-qr.py --launch --debug-session` 启动时，`StratosNetHost.exe` 先启动 Dock，约 18 秒后在同一应用环境下发出浏览器测试和匿名 HTTPS 请求。`phase1.py status` 中的 `browser=requested` 仅表示 Wine 接受了请求。用 `adb logcat -s StratosBrowser:I` 观察本轮的 `ready` 和 `probe received` 可确认请求到达 Android。测试地址被本地消费，不会打开网页。普通启动直接执行 `dockhost.exe`，不运行这些测试。
