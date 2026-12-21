# D3D12 窗口呈现探针

`StratosWsiProbe.exe` 是 x86-64 PE。它在一个普通 1920×1080 无边框窗口里，用 D3D12 direct queue 在每帧清除 RGBA8 backbuffer 并交给 DXGI。使用 flip discard，每个 backbuffer 有自己的命令分配器及 GPU 完成 fence；复用分配器的等待单独计数。默认 3 个 DXGI backbuffer、SyncInterval 0、固定 2 秒预热及至少 12 秒稳态，随后等待队列并销毁交换链。窗口关闭、非 S_OK 的 Present 或 GPU 等待超时均报告失败。程序只创建自己的设备与窗口。

在仓库根目录构建、运行离线检查：

```sh
scripts/build-wsi-probe.sh
python3 -B tools/probes/test-wsi-evidence.py
```

在目标私有前缀中使用已有带 WSI 及成功 Present 计时的 d3d12core.dll，确认 `C:\stratos-xr` 已存在。只部署探针到该目录；单纯测试该探针不需要输入视频、游戏、Steam 或账户。以下命令供**已经配好 Wine 的目标 shell** 使用，可作为现有私有 adb Wine 启动命令的内部负载。保持该启动命令的映射合并、FEX、驱动、WINEPREFIX、DISPLAY 和 LD_LIBRARY_PATH，保持相同的窗口前台与宿主 1080p 显示模式。WINE_BIN 指向该 Wine 的绝对路径，logdir 指向已有可写私有目录。两个命令顺序运行，同一 Wine 会话即可，各自创建新的客体进程和 Vulkan device。

```sh
export VKD3D_WINDOW_PRESENT=1 VKD3D_WINDOW_WSI=1
export MESA_VK_WSI_PRESENT_MODE=mailbox VKD3D_FRAME_RATE=72
WRAPPER_DISABLE_PRESENT_WAIT=1 "$WINE_BIN" 'C:\stratos-xr\StratosWsiProbe.exe' --sync 0 --seconds 12 >"$logdir/never.log" 2>&1
WRAPPER_DISABLE_PRESENT_WAIT=0 "$WINE_BIN" 'C:\stratos-xr\StratosWsiProbe.exe' --sync 0 --seconds 12 >"$logdir/normal.log" 2>&1
```

`0` 对该 wrapper 的 atoi 判定等价 Normal；Never 使用 `1`。如果启动器随后重写环境，两轮会变成同一条件，请在目标启动环境中核对。保持正常的每进程私有环境，以上开关不会改变其他应用的设备。比较 SyncInterval 时重复相同一对命令，只把 `--sync 0` 换成 `--sync 1`，并核对 CSV 的 sync0/sync1 桶，DXVK 配置可能覆盖调用值。`--buffers 2..4` 仅设置 DXGI backbuffer 数，实际 Vulkan swapchain 图像数可能不同。若需要隔离 72 FPS 限制，在下一对独立实验统一关闭该限制。

每轮正常返回后，将 stdout 和对应的两份 CSV 一并取回。日志的 pid 是 **Wine PID**；CSV 名称还包含链号及创建 tick，须选择本轮的同一对。稳态的 first_request/last_request 覆盖同一张交换链；stdout 的 Present(S_OK) 和 vkd3d 层成功呈现的数量分别核实。检查器核对请求连续、两层尺寸、对应 QPC 起点以及正常返回，并复用 scripts/window_wsi.py 的校验与分角色统计，只汇总请求序号及时间均完整落入稳态的 WSI 行；跨边界和末尾 partial 汇总行排除。末帧可能在 CPU 稳态计时结束后才呈现，因此 WSI 帧率按连续的成功呈现时间戳计算。

```sh
python3 scripts/check-wsi-probe.py never.log "$PRESENT_CSV"
```

将 PRESENT_CSV 设为本轮实际的 window-present 文件名。匹配的 window-wsi 文件需在同目录。比较 queue 的 early_acquire、late_acquire、queue_present，app 的 request_done、latency_handle、done_timeouts，waiter 的 wait_present、wait_blit，以及对应角色的 limit_sleep/spin。各线程的时间允许重叠。再对照 allocator_wait_ns 排除探针复用分配器的等待。角色中的模式桶是 vkd3d 所选模式，下层 Mesa 仍可能覆盖。功能位或设备初始化日志才可确认 presentWait 实际启用。

这个探针测轻载清屏的呈现链，未模拟游戏逐帧 CPU 工作、复杂 GPU 渲染或游戏特有的 DXGI flags。图像尺寸、像素格式、窗口焦点、Winlator flip/copy、外部限帧或热状态的差异均可改变结果。成功提交计数不能证明每帧都被物理面板显示。主机离线检查只验证格式、统计和拒绝不完整记录；PICO 的真实等待分解需要实际运行。

若从应用外部启动独立 Wine 进程，使用 `--desktop shell` 加入该前缀已有的 Winlator 窗口桌面。外部启动的探针不继承按游戏名设置的 Wine 库加载顺序。在已安装独立图形栈的调试前缀里，只给探针命令添加 `WINEDLLOVERRIDES='dxgi,d3d12,d3d12core=n,b'`。核对实际加载的三个 native 模块和驱动路径。已有 Winlator 会话提供的 ADRENOTOOLS_HOOKS_PATH、ADRENOTOOLS_DRIVER_PATH、ADRENOTOOLS_DRIVER_NAME、VK_ICD_FILENAMES、DXVK_CONFIG 需要保留。勿复制包含账号信息的完整环境。与本轮游戏对照时使用 `--buffers 2`。
