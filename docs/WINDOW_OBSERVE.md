# WinlatorXR 普通窗口 Present 诊断构建

```sh
./scripts/build-pico.sh --window-observe --offline
python3 -B tests/window-observe/test.py
```

APK 输出为 [build/wxr-observe/app/build/outputs/apk/debug/app-debug.apk](../build/wxr-observe/app/build/outputs/apk/debug/app-debug.apk)。构建复用默认 APK 的 PICO、IME、普通窗口与 FEX 配置补丁，再叠加 [window-observe.patch](../patches/winlatorxr/window-observe.patch)。旧 `--window-present` 变体的 lifetime 改动和旧计数均在其原独立构建中。新选项要求本地已有验证通过的 dawn-42 APK、对应的本地 native checkout、SDK、NDK、Gradle 发行包及其依赖缓存。此选项用独立目录锁避免并行修改。重复构建会重新铺设源文件、修正受影响文件的换行并重新应用补丁，Gradle 仍可复用该目录里的构建缓存。

默认关闭。普通 2D Activity 启动时，应用私有文件目录下的空文件 `window-present-stats` 可开启聚合。独立日志线程约每两秒以 `WxrPresentStats` 标签输出一条纯数字累计记录。诊断只读 1920×1080 内容的 Present 分支和 fence 等待，并统计对应 GL 合成与 CPU 纹理上传调用，无输入、像素、账号或窗口标识字段。移除标记后新建会话恢复默认。现有 X11 wait、通知、图像复用与 shader 路径保持原来的操作顺序。

CSV 顺序为版本、快照起点纳秒、FLIP、COPY、因偏移/宽度/高度/源非 GPU/目标非 GPU 的 COPY 次数、仅 pitch 的候选次数、源及目标 stride 的最小与最大像素数、七种 fence 结果的计数（无 SYNC、空 ID、未知、已触发、轮询后触发、超时、中断）、fence 与 COPY 各自的总纳秒和最大纳秒、有目标 draw 的 GL 回调数、目标 draw 数、CPU 上传数、GL 回调总纳秒、快照耗时纳秒。计算速率使用累计值差和实际报告间隔。COPY 原因可以重叠。同尺寸窗口无法由该记录区分。GL 回调时间涵盖 Java 提交，GPU 工作、EGL swap 和 SurfaceFlinger 不在这个时间范围内。记录使用单调时钟，和 Wine QPC 或 Android BOOTTIME 对齐需要已有时钟锚点。

三个已核验的 APK 使用同一应用 ID 和签名证书，不能并装。检查脚本只读取 APK 的公有签名证书摘要、DEX 标记和归档内容。此次同目录对照是在 `build/wxr-observe` 临时撤下 Java 诊断补丁后构建，再重新执行观测构建。对照和观测版的 24 个 native 归档条目逐字节一致。

```sh
python3 -B tests/window-observe/check-apks.py --default build/wxr-observe/apk-audit/default-control.apk
```

也可将 `--default` 指向现有默认产物，并用 `--legacy` 指定旧诊断 APK。绝对路径和 ELF build-id 会让不同目录编出的 native 字节存在差异，脚本会报告这些差异。重复构建的 APK 整体摘要可以不同。此次两次构建仅一个 DEX 归档条目内容不同，其反汇编相同。宿主自测覆盖协议分支和计数，实际 17–18 FPS 的成因还需要实机采样。

### 调试 APK 覆盖更新后的快捷方式

关闭独立测试容器、等待云同步并退出调试应用。覆盖更新前保留原 APK、三份受管入口及私有数据。在已核对签名与来源的本机候选中提取合并库摘要。默认只审计，应用前核对审计结果。更新或回退 APK 后都要执行相同检查，因为 Android 安装目录可能已变化。下例只用于已装同一候选的设备。

```sh
apk=build/wxr-observe/app/build/outputs/apk/debug/app-debug.apk
test -n "$ANDROID_SERIAL"
shim=$(unzip -p "$apk" lib/arm64-v8a/libmap_merge_shim.so | sha256sum | cut -d' ' -f1)
python3 -B scripts/window_rebind.py --serial "$ANDROID_SERIAL" --shim-sha256 "$shim"
# 确认空闲、路径和本次候选符合预期后执行
python3 -B scripts/window_rebind.py --serial "$ANDROID_SERIAL" --shim-sha256 "$shim" --apply
```

[重绑工具](../scripts/window_rebind.py)检查 xuser-4 的 StratosUITest、StratosView 和 Stratos1080 持久入口。仅修正已知 LD_PRELOAD 列表中合并库的包目录，保留原文件的其他字节。首次及每轮修改前的备份在容器私有 .window-rebind 下。启动时重新生成一次性硬解入口。事务期间保持应用关闭。若中途应用重新启动而无法安全回退，保留事务锁和备份，先对照实际文件再恢复。

### 处理单次会话

用当前应用 PID 和新建的 XServer 会话限定日志来源。会话重建后另存 CSV。不要把 PID 复用或不同来源的计数拼接在一起。

```sh
adb shell -T logcat -b main -v raw --pid="$APP_PID" -s WxrPresentStats:I | grep -E '^1,[0-9,]+$' >"$CSV"
python3 -B scripts/window_observe.py "$CSV"
python3 -B scripts/window_observe.py "$CSV" --start-ns "$START_NS" --end-ns "$END_NS"
```

时间使用 Android System.nanoTime。只统计完全落入区间的快照差，超过 3 秒的报告空档单列。首个累计值及跨界差不折算为区间内速率。版本 1 无会话标识，工具无法代为确认来源。
