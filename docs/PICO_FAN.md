# PICO Space Pro 主机散热核查

2026-12-24，对 B3110 和 PICO OS 6 进行了公开资料和实机只读核查。**目前未确认 PICO 支持手动调至主机风扇最大转速。** 本次核查没有改变温控设置，无需恢复。如需固定转速做对照实验，先向 PICO 确认当前固件是否提供此功能，以及恢复自动温控的方式。[PICO 服务支持](https://www.picoxr.com/cn/support)

- 外置主机承担主计算，评测记录了主机两侧出风口。监管资料将外置计算单元列为 B3110，其用户指南目前只有元数据。官方规格列有随附用户手册，但没有在线手动风扇档位说明。[PICO 产品规格](https://www.picoxr.com/cn/products/pico-space-pro/specs) · [B3110 监管资料](https://fccid.io/2A5NVB3110) · [主机散热结构评测](https://vrtuoluo.cn/column/vr_headsets_review/546605.html)
- 监管拆解照片显示头显也有风扇。PICO 官方明确提及 PICO 4 Enterprise 的头显风扇辅助除雾。Space Pro 是否提供对应的用户控制仍未证实。若出现除雾选项，需由 PICO 确认它控制的部件。[Space Pro 头显拆解报道](https://www.uploadvr.com/pico-space-pro-headset-spotted-in-japanese-regulatory-filings/) · [PICO 4 Enterprise 规格](https://www.picoxr.com/global/products/pico4e/specs)
- B3110 有 42 个可读 Linux 冷却设备类型，Android HAL 列出 19 个冷却设备。两份清单都未列出风扇。冷却设备状态对应其驱动的档位，例如 CPU 限频或暂停。thermalservice 和 PICO CLI 帮助均无风扇命令。[Android 热管理](https://source.android.com/docs/core/power/thermal-mitigation)

## 风扇转速接口复查

- 唯一连接的设备经系统属性确认为 B3110。普通 ADB shell 能列出一个 hwmon 设备，其可见目录无 `fan*_input` 或 `pwm*` 属性，读取设备名返回权限拒绝。可见的三个通用 PWM 控制器也拒绝读取通道数，无法确认它们对应的硬件。Linux 的 hwmon 文档将 `fan*_input` 定义为转速读数。此次未取得计算盒转速或占空比。[Linux hwmon 接口](https://android.googlesource.com/kernel/common/+/android-mainline-tracking/Documentation/ABI/testing/sysfs-class-hwmon)
- PICO 的 Unity SDK 文档将 `SetPerformanceLevels` 定义为 CPU/GPU 性能档位请求。可向 PICO 支持单独确认 B3110 当前固件是否有计算盒 RPM 读数、手动全速入口和恢复自动的操作。[PICO SDK API](https://developer.picoxr.com/reference/unity/client-api/PXR_System/) · [PICO 服务支持](https://www.picoxr.com/cn/support)

## 空闲实机采样

一次空闲采样的全局热状态为 MODERATE（2），HAL 即时 skin 为 43.22 °C，CPU5 为 54.3 °C，0 秒 headroom 为 0.908。另一次同步采样记录主机表面聚合 45.35 °C、头显表面聚合 44.66 °C、CPU 主 SoC 虚拟测点 54.3 °C、协处理器测点 60.05 °C。这些读数表示不同部位或系统热压力。使用 thermalservice 时，在 Current temperatures from HAL 区段读取即时值。[Android PowerManager 热状态](https://developer.android.com/reference/android/os/PowerManager#THERMAL_STATUS_MODERATE) · [Android 热余量](https://developer.android.com/games/optimize/adpf/thermal)

采样前按仓库设备流程核验设备，将 ANDROID_SERIAL 设为已确认的目标，然后执行一次只读采样。

    adb -s "$ANDROID_SERIAL" shell -T sh -s < tools/android/thermal-snapshot.sh

脚本输出设备 uptime、全局热状态、主机和头显测点（毫摄氏度）、CPU5 与 CPU6 当前频率上限（kHz）。本机证据仅保存在 build/pico-thermal/。对照实验可将计算盒置于开放台面并保持风口通畅，记录各轮起始读数。散热受限时暂停负载并让设备降温。公开实测中，计算盒放在封闭口袋会触发散热受限提示。[PICO Space Pro 实测](https://wearable.ofweek.com/2026-12/ART-8330-5011-30714885.html)

## AOT 跑分的温控检查

`scripts/run_aot_device.py` 在上传前、校验程序和每轮基准前后读取热状态与 CPU5、CPU6 频率上限。初检未通过时不创建输出目录，也不上传文件。后续检查失败时停止下一轮，保留诊断数据，并标记 `status.json` 的 `thermal_ok=false`。`scripts/aot_sweep.py` 拒绝分析这些结果。旧记录没有该字段，仍可回看，无法确认当时的热状态。

状态为 0 且两个频率上限可读、为正、与本组初检一致，是本项目的对照实验条件。一次程序执行期间的短暂变化可能漏采。跨组比较前还要核对各组起始温度和频率上限。不要将频率上限当成实际工作频率。

游戏退出后若仍处于热限制，检查 `adb shell dumpsys power` 的 mWakefulness 和 mStayOn。设备保持 Awake 时，空间运行时、透视和追踪仍可能占用 CPU。两组测试间可使用正常待机降温，唤醒后重新采样。不要强停这些服务。

## 临时待机和唤醒

2026-12-24，经授权对空闲且接电的 B3110 做了一次短时待机。全局热状态由 2 在约 72 秒内降至 0，计算盒表面聚合测点从 45.09 °C 降至 39.96 °C，约 4 分 24 秒的待机末期读数为 36.59 °C。头显测点在待机时报出 −40.96 °C，协处理器测点报 0 °C，这两项未作为待机温度使用。唤醒瞬间 CPU5 上限短暂变化，等待后两份间隔约 29.5 秒的 Awake 样本均为热状态 0，CPU5 和 CPU6 上限稳定于 1.9008 和 1.4976 GHz，方开始基准。结果来自一次待机，反映整机进入待机后的温度变化。在[按需透视 Direct 回归](PICO_IDLE.md#按需透视-direct-回归)中，两个短样例各自通过热检查，该对照没有测量透视节电或散热效果。

2026-12-25 的追加试验获准临时待机三次。前两次持续待机约四分钟，唤醒后各有两份样本确认设备处于 Awake、热状态为 0，且 CPU5 和 CPU6 的频率上限一致。第三次首次确认进入 Asleep，系统记录约 357 毫秒后自行唤醒，原因未确认。之后间隔约一分钟的四份样本均为 Awake、热状态 1，追加内存诊断未完成。实测应在待机期间再次确认设备仍处于 Asleep，并在唤醒后用两份间隔采样复核热状态和频率上限。遇到自行唤醒时先确认设备是否空闲并观察热状态，避免自动重复发送休眠或唤醒按键。 [FOC 真机计时](AOT_FOC.md#pico-四路计时)
