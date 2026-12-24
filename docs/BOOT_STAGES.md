# PICO 完整启动的 100 秒计量

Direct 硬解加按页失效已记录 [349.33–351.87 秒](DIRECT_BOOT_PROFILE.md)（后续 ADB 全核/超大核原型为 330.85–333.67 秒），均未达到 100 秒。下文旧窗口模式中已确认最短启动是 hw23 的 **466.60–479.60 秒**。最近有完整菜单证据的 hw38 为 **683.77–697.87 秒**，距 100 秒目标还需减少约 **583.77–597.87 秒**。本地 Linux 主机同构建（`27379955`，暖缓存）已补测完整交互主菜单基线 **99.65–100.44 秒**（见[下文](#linux-主机同构建基线2026-12-24)）；与 `boot-hw-exec`（`cache_state: unknown`）的实测比值为 **3.48×–3.53×**，因头显端缓存状态未配平，`boot_compare.py` 验收仍为 `unverified`。

## 验收口径

起点使用本次游戏进程的创建边界。终点使用同一进程的完整主菜单，有地球背景、菜单控件且窗口响应。以同次 PICO `CLOCK_BOOTTIME` 记录为准。全程计入人工等待。`manual_waits` 若已单独确认可保留用于诊断，扣除后的值不进入两项验收。

- `absolute_100s` 的耗时上界 ≤100 秒为 `pass`，下界 >100 秒为 `fail`。区间跨线、缺进程创建或缺完整菜单均为 `unverified`。失败结束和只看到 Start 的运行也按缺少菜单处理。
- `host_2x` 按 `boot_compare.py` 的匹配规则单独判断。两端需要相同 Steam 构建和可核实的相同缓存状态，各自使用本机 `CLOCK_BOOTTIME` 先计算用时，随后比较区间。上界相对下界能确认 PICO ≤主机 2 倍才通过。主机缺失、时钟无效、构建或缓存不匹配都不改变 100 秒判定。
- 退出码表示 `absolute_100s`，`0` 通过、`1` 超限、`2` 未验证或 PICO 输入错误。自动化读取 `host_2x.verdict` 得到独立的主机结论。

## 预先固定的分段

复测时可先用 `python3 -B scripts/boot_stages.py "$run/boot.json" --watch "$run/watch"` 查看进行中的记录。这里的 `$run` 是同轮本地采样目录，两个输入分别由 `pico_boot.py --record` 和 `live-probe.sh watch` 生成。输出的 `budget_diagnostics.cumulative_from_process_created` 列出每个里程碑的累计耗时、剩余预算和超时范围，单位均为纳秒。若区间跨过 100 秒，剩余和超时的下界都为零。

`first_definitely_over_budget` 是累计耗时下界严格超过 100 秒的首个已观测里程碑。它只说明在这个观测点已经超时，不能据此确定具体跨线时刻或归因。缺少里程碑时对应条目为 `null`。缺少完整菜单时，整轮判定仍为 `unverified`，退出码为 2。

| 起止点 | 数据来源 | hw38 用时区间（秒） |
|---|---|---:|
| 进程创建至第三组挂载完成 | 创建记录、轮询首次读到 3 | 104.99–115.01 |
| 第三至第四组挂载完成 | 轮询计数分别跨至 3、4 | 280.99–301.01 |
| 第四组挂载完成至目视确认 Start | 轮询首见 4、`ao4 begin/end` | 253.99–267.36 |
| 目视确认 Start 至点击 | `ao4` 与第一次 `click` 的操作包络 | 19.50–23.73 |
| 点击至可交互菜单 | 第一次 `click` 至 `menu_ready`，由 `ao6`/`ao7` 支撑 | 0.05–15.01 |
| 第四组挂载完成至可交互菜单 | 粗轮询和已有菜单证据的汇总区间 | 277.77–301.87 |

hw38 首次看到第 3 组和第 4 组的轮询年龄分别是 113 和 404 秒，明确的在前样本分别是 107 和 398 秒。工具给粗轮询边界两侧各放宽 2 秒，然后用已验证进程创建的时钟范围转换。遇到缺失值不把它视为零，没观察到目标计数或没有其之前的明确更低计数时保留空值。轮询日志没有进程身份，须由操作者配对同轮；其计数和日志中的单组时长只用于分段。hw38 游戏日志报告第四组本身 294.1908 秒。表中的 280.99–301.01 秒是两个完成点之间的经过时间。独立区间共享相邻端点，不能把各段上界或下界相加替代总启动。此前 Linux 主机约 40.163 秒也是单组挂载用时，不能用作主机完整用时。

Start 的目视确认时刻晚于或等于实际首次出现时刻。确认至点击的间隔只描述两次观察，未证明整个间隔只在等待输入。hw38 的已有 `manual_waits` 仍为 `null`。100 秒复测优先同口径记录初始化到挂载末、挂载末到 Start 两段。hw38 两段各自都超过整项预算，单独缩短点击等待不能达标。

## Linux 主机同构建基线（2026-12-24）

在同一 Steam 构建 `27379955` 下，对本地 Linux 主机（AMD Ryzen AI 9 365 10C/20T、NVIDIA GeForce RTX 5070 Laptop GPU、30 GiB RAM、KDE Plasma Wayland + XWayland `2880×1800` 无边框窗口、DLSS、Proton `proton-cachyos-native` / compatdata `11.0-100`、暖缓存 `warm`）实测完整启动至可交互主菜单。以 `CLOCK_BOOTTIME` 记录进程创建，通过 XWayland 窗口抓图与 `VFSTimings.csv` 追踪各阶段，在检测到“开始”按钮后 0.21 秒内通过 Wine 内 `SendInput` 自动点击，无人工等待；完整菜单出现后以 `WM_NULL` 验证消息泵响应并正常关闭退出。

| 阶段 / 里程碑 | 相对进程创建（秒） | 说明 |
|---|---:|---|
| Steam 发起至游戏进程创建 | -6.44 → 0.00 | `steam -applaunch 2537590` 拉起耗时 6.44 s |
| 窗口创建（`2880×1800`） | 14.48 | XWayland 窗口就绪并激活 |
| VFS 第 1、2 组挂载完成 | 17.77 | 游戏内 `06s.254ms`（合计 0.54 s） |
| VFS 第 3 组挂载完成 | 30.93 | 游戏内 `19s.449ms`（总计 0.41 s） |
| VFS 第 4 组挂载完成 | 67.83 | 游戏内 `56s.310ms`（主执行 29.36 s、系统更新 0.83 s、广播 6.66 s、总计 36.86 s） |
| 挂载后至出现“开始”按钮 | 96.37–97.41 | 96.37 s 仍为 88% 加载世界数据，97.40 s 首次出现“开始”（第 4 组后耗时 28.54–29.58 s） |
| 自动点击“开始” | 97.62–99.46 | `start` + `start-select`（`manual_waits: []`） |
| **完整可交互主菜单呈现** | **99.65–100.44** | 99.66 s 为黑屏过渡，100.43 s 地球及全部功能卡片就绪；`WM_NULL` 响应 7 ms |
| 含 Steam 拉起总耗时 | 106.09–106.87 | 自 `steam -applaunch 2537590` 起计 |

- **复测一致性与口径说明**：先前热身首轮（因中途切换抓图方式含人工等待，未计菜单总时）观测到 VFS 第 3 组完成于 33.07 s、第 4 组内部总计 37.58 s（主执行 29.58 s、系统更新 0.84 s、广播 7.17 s），与上表干净轮次一致。本记录为单次完整暖缓存复测，未覆盖冷缓存或多轮统计分布；主机侧未附带移动端的 `-FastLaunch` 或降画质配置。
- **与 PICO 对比**：本地未入库记录保存在 `build/full/host-run2.json`。与 PICO Direct 基线 `build/boot-hw-exec/complete.json`（349.33–351.87 s）按 `boot_compare.py` 计算，耗时倍率为 **3.48×–3.53×**（因头显记录 `cache_state` 为 `unknown`，判定仍为 `unverified`）；相对后续 ADB 8 核原型（330.85–333.67 s）约为 **3.30×–3.35×**。

```bash
python3 -B scripts/boot_compare.py build/full/host-run2.json build/boot-hw-exec/complete.json
```

## 复算

```bash
python3 -B scripts/boot_stages.py build/full/hw38-complete.json \
  --watch build/pages/hw38.log --host build/full/host2.json
```

可选 `--marks` 文件采用版本 1，含 `clock`、`pid`、`start_ticks`、`build_id` 和 `milestones`。仅接受 `start_confirmed` 与 `start_clicked`，各自使用 `earliest_ns`、`latest_ns`。记录标记时，用操作前后 `pico_boot.py` 的同轮时钟采样包住各事件。`menu_ready` 由已核对窗口的完整启动记录给出。用下例复算上表，进程替换只传递现有 hw38 数值。

```bash
python3 -B scripts/boot_stages.py build/full/hw38-complete.json \
  --watch build/pages/hw38.log --host build/full/host2.json \
  --marks <(python3 -B - <<'PY'
import json
from pathlib import Path

record = json.loads(Path('build/full/hw38-complete.json').read_text())
marks = {key: record[key] for key in ('schema_version', 'clock', 'pid', 'start_ticks', 'build_id')}
marks['milestones'] = {
    'start_confirmed': {'earliest_ns': 42488520000000, 'latest_ns': 42491879999999},
    'start_clicked': {'earliest_ns': 42511380000000, 'latest_ns': 42512249999999},
}
print(json.dumps(marks))
PY
)
```

| 历史轮次 | 已确认的完整用时下界至上界（秒） | 100 秒判定 |
|---|---:|---|
| hw3 | 493.91–500.31 | `fail` |
| hw11 | 781.52–792.27 | `fail` |
| hw14 | 572.43–584.81 | `fail` |
| hw17 | 489.03–502.34 | `fail` |
| hw23 | 466.60–479.60 | `fail` |
| hw25 | 569.64–582.11 | `fail` |
| hw38 | 683.77–697.87 | `fail` |
| hw37 | 缺少可交互菜单 | `unverified` |

```bash
python3 -B -m unittest discover -s tests -p 'test_boot*.py'
```

### 加载画面负载对照

`--boot-30hz` 仅适用于 launch。它在该进程的临时环境指定 `VKD3D_FRAME_RATE=30`，由已有 vkd3d-proton 交换链限速。只用来验证加载界面和资源处理的争用，**直到本次游戏退出才解除**。不改永久快捷方式、内部渲染尺寸、抗锯齿或硬件解码器。该运行不能用于任何场景的帧率验收。要比较时关闭游戏，等 Steam 完成云同步并正常退出与关闭调试容器，再从命令中删去此选项重新启动。真实的提交间隔、视频输出与解码器状态应另行记录。

```sh
python3 -B scripts/window_1080.py install --core-lto --pace --wsi
python3 -B scripts/window_1080.py launch --steam-tray --boot-30hz --core-lto --pace --wsi --gpu-color --conversion-meta
```
