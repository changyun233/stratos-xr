# PICO Space Pro 后台降载

游戏退出后的冷却优先使用系统正常待机。继续运行 MSFS 2024 时，使用 WinlatorXR 的 PICO 独占 OpenXR 入口，关闭不需要的应用透视，保留头部追踪和 Quad-Views 眼动追踪。公开资料和当前源码可以确认这些控制路径，具体节电量以及 Space Pro 固件在待机时停用哪些服务仍需实机测量。

## 独占模式和透视

- PICO OS 6 将 Shared Space 多任务模式和 Fully Immersive 应用区分开。官方说明 Fully Immersive 应用独占运行，其他应用退出。系统仍可为独占 MR 应用提供透视。公开文档未说明该模式会停用哪些系统服务或驻留 AI 模型。WinlatorXR 的 `com.winlator.xr.runtime.Pico` 在清单中声明 `pvr.app.type=vr`，运行于 `:vr_process`。`scripts/xr_direct.py` 使用该组件。WinlatorXR 内部的 Immersive 开关控制应用内显示和头部输入映射，系统模式由启动入口决定。 [PICO 空间应用类型](https://developer.picoxr.com/document/discover/spatial-app-types/) · [WinlatorXR 清单](../external/WinlatorXR/app/src/main/AndroidManifest.xml) · [Direct 启动脚本](../scripts/xr_direct.py)
- WinlatorXR 的 `use_pt` 默认开启。虚拟屏幕可以使用应用透视。进入 Direct VR 后，只有应用透视开启且启用了视野外透视或色键才请求透视。基准 APK 在渲染器初始化时启动整个透视功能，在帧循环中只暂停或恢复透视层。按需构建在首次需要透视时创建句柄并依次启动功能、恢复重建层。关掉透视或进入无需透视的 VR 画面时，先暂停重建层，再暂停功能。`STOPPING` 会在 `xrEndSession` 前暂停透视，销毁渲染器时先释放层再释放功能。Khronos 规定功能暂停后运行时可以释放相关资源。PICO 的实际资源和功耗变化仍需实机对照。 [WinlatorXR 应用设置](../external/WinlatorXR/app/src/main/java/com/winlator/xr/XrActivity.java) · [按需合成补丁](../patches/winlatorxr/pico-passthrough-on-demand.patch) · [启停实现](../tools/xr_host/xr_passthrough.c) · [Khronos xrPassthroughPauseFB](https://registry.khronos.org/OpenXR/specs/1.1/man/html/xrPassthroughPauseFB.html)
- Shared Space 可以切换到系统虚拟环境并关闭闲置窗口。Space Pro 产品页确认旋钮可以进入沉浸虚拟环境；这条路径是否暂停环境透视采集、降低系统服务开销，需要单独对照。系统环境和应用合成层各有自己的开关。 [PICO Space Pro](https://www.picoxr.com/cn/products/pico-space-pro) · [PICO Shared Space](https://developer.picoxr.com/document/spatial-sdk/learn-about-pico-spatial-sdk-and-spatial-apps/)

用 `bash scripts/build-pico.sh --quad-xr --passthrough-on-demand --offline` 构建独立的 arm64 调试 APK，产物位于 `build/wxr-quad-xr-passthrough-on-demand/app/build/outputs/apk/debug/app-debug.apk`。用 `bash tests/test-xr-passthrough.sh` 在宿主模拟 OpenXR 的创建、启停、故障恢复和销毁。实机对照可用 `StratosXR` 日志中的 `Application passthrough resumed` 和 `Application passthrough paused` 检查功能切换，分别确认虚拟屏幕、Direct VR、视野外透视、色键和会话退出的可见效果。

## 保持唤醒和待机

- Android 开发者选项的 Stay awake 会在接电时保持亮屏，若固件提供该开关，空闲测试时可先关闭。应用前台也可请求保持亮屏。WinlatorXR 的 `XServerDisplayActivity` 在启动时无条件调用 `AppUtils.keepScreenOn(this)`，PICO 活动通过 `XrActivity` 继承该行为。Android 在活动进入后台后允许按正常策略熄屏。局部唤醒锁还可能让熄屏设备继续运行 CPU。因此应分别记录是否亮屏、是否保持唤醒以及是否进入待机。 [Android 开发者选项](https://developer.android.com/studio/debug/dev-options) · [Android 保持亮屏](https://developer.android.com/develop/background-work/background-tasks/awake/screen-on) · [Android 唤醒锁](https://developer.android.com/develop/background-work/background-tasks/awake/wakelock) · [WinlatorXR 前台活动](../external/WinlatorXR/app/src/main/java/com/winlator/cmod/XServerDisplayActivity.java)
- 冷却前正常退出游戏和 XR，会话关闭后再通过当前固件提供的休眠入口进入待机。WinlatorXR 在 OpenXR 收到 STOPPING 时调用 `xrEndSession`，Android 活动的普通暂停和退出走不同路径。PICO 已公开记录 OS 5.8.0 的手动休眠入口；Space Pro 的菜单路径、触发延迟和待机后的调试连接需以本机固件为准。保持系统空间、追踪和温控服务由设备自行管理。 [WinlatorXR 会话状态处理](../external/WinlatorXR/app/src/main/cpp/xr/renderer.c) · [PICO OS 5.8.0 更新说明](https://developer-cn.picoxr.com/en/blog/en_os580/) · [PICO 服务支持](https://www.picoxr.com/cn/support)

## 对照采样

可依次比较游戏退出后的 Shared Space 透视、Shared Space 虚拟环境和正常待机。在游戏内另做独占模式的应用透视开关对照，固定场景、追踪设置、刷新率和供电状态。记录各轮起始热状态、经过时间、电源状态、主机及头显温度和 CPU5/CPU6 频率上限。待机可能导致调试连接中断，唤醒后立即取样并记录唤醒至采样的延迟。按现有热检查判断是否开始下一轮。 [现有热检查与采样流程](PICO_FAN.md)

设置已核验的 `ANDROID_SERIAL` 后，可用下列命令采集三次间隔 60 秒的空闲对照。脚本同时记录 Android 唤醒状态、接电类型、Winlator 进程以及匹配的 Wine、Steam、模拟器进程名。证据保存在本机 build 目录。

```bash
(
    set -e
    : "${ANDROID_SERIAL:?请设置已核验的设备序列号}"
    mkdir -p build/pico-thermal
    out=$(mktemp -d build/pico-thermal/idle.XXXXXXXX)
    for n in 1 2 3; do
        date -u +%FT%TZ > "$out/$n.txt"
        adb -s "$ANDROID_SERIAL" shell -T sh -s < tools/android/thermal-snapshot.sh >> "$out/$n.txt"
        if [ "$n" -lt 3 ]; then sleep 60; fi
    done
    printf '%s\n' "$out"
)
```

## B3110 复查

2026-12-24，未检测到 WinlatorXR 的 :vr_process，电源状态 Awake、mStayOn=true。一次间隔 1 秒的 top 采样中，空间运行时、透视、追踪和 OpenXR 运行时分别占单核的 95%、40%、24% 和 22%。随后热状态 2，计算盒表面聚合测点 46.56 °C。该结果只说明系统负载能在应用退出后持续，无法单凭 CPU 占用分摊发热量。此前系统 stay_on_while_plugged_in 设置读数为 0，不能由 mStayOn 推断开发者选项开启。未操作待机、旋钮或系统服务。

随后在设备无人使用且得到本次授权后，用 Android 的休眠键和唤醒键做了一次临时待机。设备在接电状态由 Awake 转为 Asleep，约 72 秒后热状态降至 0，约 4 分 24 秒后唤醒。待机期间的一秒采样中，空间运行时约占单核 9%，OpenXR 运行时约 1%，追踪进程读数为 0%。设备由系统管理待机，开发者设置保持原值。温度和唤醒后的频率复核见[待机测点](PICO_FAN.md#临时待机和唤醒)。

## 按需透视 Direct 回归

原版与按需透视对照包各跑一次同配置的 `hello_xr -g D3D12`。两次均通过四视图、2,100 次宿主新绘制，客户端在 2,100 帧检查点记录 2,098 次 AHB 释放，实例和 Wine 正常退出。标准样例的会话快捷方式设为 `use_pt=0`，本次日志未确认运行时是否支持 `XR_FB_passthrough`，也未观测到透视启停。结论限于关闭应用透视的 Direct 回归。

对照包通过 `scripts/build-passthrough-control.sh` 生成。脚本要求本地原版 APK 与已核验摘要一致、存在同签名的按需透视调试构建、Android Build Tools 35.0.0 和相同的本地调试签名密钥。脚本验证 APK 的签名、对齐及全部条目，只有 `lib/arm64-v8a/libxr.so` 内容可变。完整重建包的多个其他原生库也有差异，因此实测使用单库对照包。部署前需确认已安装 APK 可凭摘要匹配回滚副本、设备空闲且热状态为 0。测试后已原位回装原版、核实设备端摘要，并修正 `StratosDirect` 引用的包内 shim 路径。
