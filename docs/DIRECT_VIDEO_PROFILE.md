# Direct 启动视频硬解复测

2026-12-24，PICO B3110，Steam 27379955，Turnip V37，oryon-10x，4096/5120 MiB，桌面 1280×720。两轮使用 `vr_profile.py apply --quad-10x` 和 `xr_direct.py --game-webview --10x`，未启用视频冻结。目标是确认正常播放期间高通 MediaCodec 是否替代了软件 H.264。按要求提前关闭游戏，两轮均不计入完整启动验收。缓存冷热未知，先软解后硬解，每种配置只测了一轮。

[运行时审核](DIRECT_PICO.md#direct-启动视频硬解)确认硬解轮同一游戏进程中 `c2.qti.avc.decoder` 持续输出 3840×2160 NV12。四次审核累计报告 507、1240、2672、4574 帧，期间 Adreno NV12 到 BGRA 转换累计达到 4560 帧。未发现软件视频解码插件或硬解错误。这里的数字只代表播放和转换进度。

## 采样

使用 Perfetto v59.1。下表每行约 5 秒，按游戏进程的调度片段累计多线程 CPU 秒。两轮各自以进程创建为零点，年龄来自 BOOTTIME 侧车。相近年龄的加载状态可能不同。

| 播放路径 | 进程年龄（秒） | 游戏 CPU 秒 | av:h264 线程 CPU 秒 | 主线程运行秒 | 主线程就绪等待秒 |
|---|---:|---:|---:|---:|---:|
| 软件 | 100.06–105.04 | 23.06 | 5.89 | 1.895 | 0.757 |
| 硬件 | 99.65–104.64 | 21.66 | 0 | 2.468 | 1.022 |
| 软件 | 146.84–151.83 | 23.63 | 5.89 | 2.712 | 1.465 |
| 硬件 | 146.05–151.05 | 21.28 | 0 | 3.344 | 1.238 |

约 146 秒的两段采样中，游戏总 CPU 用时下降 2.35 秒，主线程运行增加 0.632 秒。调度等待依然存在。软件轮第四组 VFS 耗时 325.6974 秒，其中主执行 290.1075 秒。硬件轮截至第 154 秒只确认三组完成，随后请求退出。没有第四组完整对照，也没有可交互主菜单成绩。两轮的第三组首次观察年龄分别为 104 秒和 93 秒。下一轮应在相同缓存条件下量到完整菜单，再判断离 100 秒目标的差距。

## 复算

原始文件留在本机忽略目录。软件轮使用 `build/boot-sol/{a95,a145}.pftrace`，硬件轮使用 `build/boot-hw-sol/{a95,a145}.pftrace`。用同目录的 `boot.json`、`watch` 及采样侧车按 [Perfetto 采样说明](BOOT_PROFILE.md) 复核。硬件轮缺少第四组结束边界，工具将相关片段标为 unknown_or_transition。用下列 SQL 在 Perfetto v59.1 查询各轮，示例为硬件轮，软件轮将 22614 换成 12839。时钟常量取各轮 boot.json 的 process_created.earliest_ns，分别为 22070360000000 和 21379120000000。

```sql
SELECT round((min(sc.ts)-22070360000000)/1e9,2) age_s,
round(sum(sc.dur)/1e9,2) game_cpu_s,
round(sum(iif(t.name GLOB 'av:h264*',sc.dur,0))/1e9,2) h264_s,
round(sum(iif(t.name GLOB 'multiqueue*',sc.dur,0))/1e9,2) queue_s,
round(sum(iif(t.name GLOB 'ACE: Render*',sc.dur,0))/1e9,2) render_s
FROM sched sc JOIN thread t USING(utid) JOIN process p USING(upid)
WHERE p.pid=22614 AND sc.dur>0;
SELECT round((min(ts)-22070360000000)/1e9,2) age_s,
round(sum(dur)/1e6) covered_ms,
round(sum(iif(state='Running',dur,0))/1e6) cpu_ms,
round(sum(iif(state in ('R','R+'),dur,0))/1e6) ready_ms,
round(sum(iif(state='D',dur,0))/1e6) blocked_ms
FROM thread_state JOIN thread USING(utid)
WHERE tid=22614 AND dur>0;
```
