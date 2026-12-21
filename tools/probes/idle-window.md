# 1080p 窗口非活动观测

该探针在同一 Wine 会话中每秒记录一条状态，可将游戏主窗口的焦点变化和最后输入年龄与同一时钟的呈现记录对齐。它适用于项目中的 Wine 11、名为 `shell` 的现有输入桌面和已经位于前台的 1920×1080 `AceApp` 客户区。PID 参数使用十进制 Wine 客体 PID，和 window-present 文件名中的 PID 一致。

在仓库根目录构建并运行离线测试。

```sh
bash tests/test-idle-window.sh
```

产物为 `build/idle-window/StratosIdleWindow.exe`。脚本复用本地 llvm-mingw 和 Wine 头文件，生成 x86-64 GUI 子系统 PE，测试使用宿主模拟的 Win32 查询。可单独运行 `bash scripts/build-idle-window.sh` 来构建 PE。

在另一次授权实测中，将 EXE 放在该前缀私有的 `C:\stratos-xr` 目录。保留已有会话的 Wine 环境和桌面；将 `WINE_BIN` 指向实际 Wine，将 `WINE_PID` 设为已经确认的目标。示例运行 150 秒，默认 120 秒，允许 1 至 900 秒。

```sh
"$WINE_BIN" 'C:\stratos-xr\StratosIdleWindow.exe' --pid "$WINE_PID" --seconds 150
```

程序将自己的无窗口线程关联到已有的 `shell` 桌面，比较该桌面和当前输入桌面的对象句柄，核对前台窗口的 PID、类名、可见性、最小化状态与客户区尺寸。成功后用 `CREATE_NEW` 创建 `C:\stratos-xr\idle-window-<启动QPC纳秒>.csv`。同目录可同时存在多次采样的结果。窗口销毁或替换后本轮终止。程序不创建窗口、不切换输入桌面、不发送窗口消息或输入。

| CSV 字段 | 含义 |
| --- | --- |
| `timestamp_ns` | 本行查询结束时的 Wine QPC，换算成纳秒，与同次运行的 window-present 和 window-wsi 可直接对齐 |
| `foreground` | 原 `AceApp` 窗口是当前 `shell` 输入桌面的前台窗口，值为 0 或 1 |
| `thread_focus` | 目标 GUI 线程的焦点在原窗口或其子窗口，值为 0 或 1。Wine 可能在失去前台时保留该线程的焦点 |
| `minimized` | 原窗口的 `IsIconic` 值，0 或 1 |
| `last_input_age_ms` | 观察时 Wine 最近一次记录的输入距今多少毫秒，用 32 位 TickCount 的模减法处理回绕。失去前台或采样中检出前台变化时留空 |

输入年龄是当前 Wine 会话的计时，无法证明该次输入由目标程序消费。所有行均省略窗口标题、进程或账户名称、句柄、坐标、按键及输入设备信息。后台期间查询原目标的布尔状态。每次采样非原子，间隔内瞬时失焦可能漏过。计划时间点被抢占时保留实际时间戳，跳过错过的时间点。

退出码 0 表示完整结束，2 表示命令行无效，3 表示初始条件不符，4 表示采样条件改变或查询失败，5 表示写文件失败。初始条件不符时不会创建日志。分析时间窗时同时核对退出码、起止时间覆盖和可见的观测空档。

建议在自然进入场景后立即开始一次连续观测，在无额外交互的 120 秒里将末次输入年龄、焦点布尔切换和出现约 100 毫秒帧间隔的时间对齐。比较变化前后的 WSI 请求数、各线程等待时间和限速睡眠。Wine 的前台状态与 Android Activity 的前台状态分别记录。现有 D3D12 清屏探针另跑一轮 `--seconds 120`，可验证相同呈现栈在较长静置下是否也会进入 10 FPS。
