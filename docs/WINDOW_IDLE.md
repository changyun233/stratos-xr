# 2D 游戏窗口呈现与非活动诊断

在同一 Wine 会话中，按 [idle 探针说明](../tools/probes/idle-window.md)采集 1920×1080 游戏窗口的 `idle-window-*.csv`，并保留同一游戏交换链的原生 `window-present-*.csv`。记录传给探针的 Wine 客体 PID 和探针退出码。正常完整采集的退出码为 0。场景画质与帧率验收仍使用 [window_fps.py](../scripts/window_fps.py)。

```sh
python3 -B scripts/window_idle.py "$PRESENT_CSV" "$IDLE_CSV" \
  --scene-json "$SCENE_JSON" --expected-graphics-sha256 "$GRAPHICS_BASELINE_SHA256" \
  --wine-pid "$WINE_PID" --idle-exit-code "$IDLE_EXIT_CODE"
```

所有时间戳直接使用 Wine QPC 纳秒。工具用原生呈现文件名核对 Wine PID，idle CSV 本身没有 PID 或会话标识，采集记录须能确认两份文件来自同一会话。场景 JSON 可提供分析边界、文件摘要和固定画质证据。也可用 `--start-ns` 和 `--end-ns` 同时指定边界，两者必须在场景范围内。两项均省略且无场景 JSON 时使用两流共同覆盖的时间。有呈现数据但缺 idle CSV 的历史样本可以单独诊断帧时间。

每个 1 秒桶使用左闭右开的区间。帧间隔按其结束的 Present 时间归入一桶，跨桶的间隔保留完整时长。各桶输出帧数、间隔样本、中位数、极值、序号空洞和边界覆盖。空桶的中位数为空。首次 95–105 毫秒区间要求连续 10 个完整且有 Present 边界覆盖的秒桶，每桶的中位数都在闭区间内。结果同时记录首个合格秒桶和前一桶中位数。时间定位精度为一秒，实际节奏变化可以发生在桶内。

idle 部分保留桶内各行及边界前后可见的行。探针约每秒采样一次，默认任意相邻观测超过 1.5 秒便标记空档，可通过 `--max-idle-gap-ms` 调整。状态与输入年龄只描述采样时刻，查询之间可能漏过短暂切换。输入年龄属于整个 Wine 会话，允许计数回绕。失去前台后为空，无法据此确认游戏消费了哪次输入。退出码未知或非零时，已记录的行仍可用于定位，但采集上下文会标为不完整。

历史 hw3 主菜单和自由飞行地图的首个 10 秒区间分别位于各场景开始后 39–49 秒与 30–40 秒。两段都缺同次 idle CSV，无法核对窗口状态与输入年龄。
