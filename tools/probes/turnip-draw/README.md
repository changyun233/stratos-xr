# 1080p D3D12 过绘探针

`StratosDraw.exe` 在 DXGI 枚举的非软件 Adreno 适配器上建立 D3D12 DIRECT 队列，以 1920×1080、RGBA8_UNORM 绘制。可用它在同版驱动上比较 Turnip 的渲染策略。探针使用离屏纹理，测量范围到 GPU 渲染和 fence 完成为止，不包含 Present、窗口合成或多帧并行吞吐。

## 构建、运行与比较

在仓库根目录执行。交叉构建默认使用 `build/fibers/toolchain` 的 llvm-mingw 及已初始化的 `external/Proton/vkd3d-proton` 的两个公开测试 DXBC 头文件。可用 `LLVM_MINGW`、`VKD3D_SOURCE` 指定本地副本，用 `TURNIP_DRAW_OUT` 指定输出目录。

```sh
bash scripts/build-turnip-draw.sh
bash tests/turnip-draw/test.sh
```

默认产物为 `build/turnip-draw/StratosDraw.exe`，类型为 x86-64 Windows 控制台 PE。当前固定工具链重建 SHA-256 为 `77ac27aaa24252672e841e7c61abab84db1dab933611b9ae00f3ef12be7b6bac`。离线测试在临时目录重建 PE、核对摘要，并将独立逐矩形 CPU 混合模拟与扫描线参考结果逐像素核对，覆盖两个工作集的全部七种颜色相位。Python 测试另外校验输出截断、缺轮、摘要变化和不匹配的 A/B 参数。

同一 Wine 前缀、同一驱动及 vkd3d 配置下，每种策略从外部设置进程环境，分别启动新进程。默认策略继承容器基线；测试显式选项前确认基线环境。两组命令示意如下，另一个候选的变量值为 `prefer_gmem`。

```sh
wine StratosDraw.exe both 8 24 24 > A.stdout 2> A.stderr
TU_AUTOTUNE_ALGO=bandwidth wine StratosDraw.exe both 8 24 24 > B.stdout 2> B.stderr
python3 -B scripts/turnip_draw.py compare A.stdout B.stdout
```

三个整数依次为每工作集的轮数、每轮帧数及预热帧数。第一项也可选 `low` 或 `high`。使用 `both` 时先 low 再 high。保持相同顺序或在独立进程中单测，交替默认与候选的运行次序。须记录进程退出码 0，并保留完整 stdout。严格比较器要求终行 PASS，全帧摘要、每轮参数、适配器标识及 API 层级匹配。它无法从 stdout 验证驱动版本、环境变量或进程退出码，这三项由运行方记录。

## 负载、时间与图像

每帧均为 12 次 draw、一个显式 BeginRenderPass(CLEAR) 至 EndRenderPass(PRESERVE)，中间无查询、屏障或附件切换。low 使用互不重叠的竖条，平均覆盖 1.0000 次。high 使用重叠矩形，平均覆盖 11.0896 次。每个通道只取 0 或 1，以精确的布尔混合让每次覆盖参与结果。每轮最后一帧在单独提交中读回，略过行末 padding，用 CPU 参考检查全部 2,073,600 个像素；任一字节不符即失败。

GPU 时间戳夹住渲染通道，结束时间戳之后才 resolve；每帧提交后等待 fence。submit_wait 由 CPU 计时，覆盖提交、GPU 工作、时间戳 resolve 和 fence 等待，排除录制、整图读回及 CPU 像素检查。每轮输出平均时间、GPU 中位数和第 95 百分位。GPU 时间戳可能包含抢占或依赖。

`d3d12_render_pass_tier=0` 是 vkd3d 对 D3D12 OPTIONS5 的能力声明。这一版本显式填写 tier 0，同时实现了本探针调用的 BeginRenderPass 和 EndRenderPass。PASS 表明此基本 CLEAR/PRESERVE 序列的已校验输出正确。该字段无法确定 Vulkan 驱动是否合并或拆分工作、是否选择 GMEM/SYSMEM，或是否调用了某种 autotune 算法。判断实际选择需要独立的驱动级证据。[能力声明](../../../external/Proton/vkd3d-proton/libs/vkd3d/device.c#L9423) · [BeginRenderPass](../../../external/Proton/vkd3d-proton/libs/vkd3d/command.c#L18810) · [EndRenderPass](../../../external/Proton/vkd3d-proton/libs/vkd3d/command.c#L19103)

## V37 三种策略的 s0 对照

离线分析命令读取指定目录中 `s0-m{default,bandwidth,prefer_gmem}-run{1,2,3,4}/output.txt`。十二次运行全部通过严格检查。每种策略、每个工作集共四次独立进程运行，32 轮、768 个计时帧。共有 192 张完整读回图通过逐像素校验。

```sh
python3 -B scripts/turnip_draw.py series build/turnip-pressure-review/draw
```

| 负载 | 策略 | 四次运行的 GPU 均值，ms | 全部帧 GPU 均值，ms | 轮内 P50 的中位数，ms | 轮内 P95 的中位数，ms | submit_wait 均值，ms |
|---|---|---|---:|---:|---:|---:|
| low | 默认 | 0.2919 / 0.1395 / 0.2686 / 0.1953 | 0.2238 | 0.1256 | 0.1329 | 0.7680 |
| low | bandwidth | 0.9692 / 0.4621 / 0.4582 / 0.2929 | 0.5456 | 0.2279 | 0.2563 | 1.1546 |
| low | prefer_gmem | 0.2810 / 0.4397 / 0.4698 / 0.3542 | 0.3862 | 0.2059 | 0.2372 | 0.8969 |
| high | 默认 | 2.4417 / 1.8059 / 2.6745 / 1.8268 | 2.1872 | 1.1738 | 6.8974 | 2.7718 |
| high | bandwidth | 2.0960 / 2.5598 / 2.5047 / 2.6619 | 2.4556 | 1.2414 | 7.2930 | 3.0940 |
| high | prefer_gmem | 1.5942 / 2.1652 / 2.8454 / 2.7462 | 2.3377 | 1.3067 | 7.7271 | 2.8857 |

本次保留默认。对 low，默认 GPU 均值在四组中均快于 bandwidth，在三组中快于 prefer_gmem。对 high，bandwidth 与 prefer_gmem 分别只有两组和一组快于同编号默认；其总均值分别高约 12.3% 和 6.9%。各轮帧数相等，故总均值可由归档的四位小数轮均值重建；归档精度与仅保留轮内摘要限制了可得统计量，不能据此重建全部帧的 P95。此对照未测游戏帧率和内存驻留，也未记录实际 GMEM 选择。
