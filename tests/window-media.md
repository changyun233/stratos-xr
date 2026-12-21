# Wine 媒体会话关闭回归测试

在已完成 `scripts/build-arm64ec.sh` 的 Linux 工作区，先生成独立的 Wine 副本和 ARM64X DLL，再用 GCC 跑宿主测试。已有对应构建时只运行第二条命令。

```sh
./scripts/build-window-media.sh
./tests/test-window-media.sh
```

测试直接包含 `build/mf/window-current/wine-src/dlls/mfmediaengine/main.c`，使用 pthread 和模拟的 Media Foundation 接口。工作线程持有会话锁，直到调用线程从 `Shutdown` 返回。原同步实现会在该场景下互相等待，测试脚本在 15 秒后以 124 退出。补丁应先返回，再由工作线程关闭会话。

测试重复 1,000 次，每次覆盖锁竞争、工作项入队失败和无媒体源三种情况，同时检查重复关闭、源释放次数及关闭后到达的会话和首帧事件。入队失败和无源时应同步关闭。脚本不访问设备或游戏。

此测试无法确认设备上原先持锁的线程，也未模拟真实解码器、COM 引用计数或系统工作队列。设备诊断可用 `WINEDEBUG=-all,trace+stratosmedia`。需要同时核对关闭完成日志、交互画面和持续出帧。只看到入队日志时，工作队列可能仍被占用。

## 验证实际装载

只对 `xuser-4` 独立窗口做此实验。上游 Wine 的 `load_builtin` 遇到内置标记时会优先选 Proton 自带的同名库。即使 system32 文件的校验值正确，游戏仍可能使用原代码。这里的 `mfmediaengine` 是独立的 PE COM 实现，构建指定 `--prefer-native`，不调用 Unix 分派器。安装器先校验带内置标记的构建，随后只把测试前缀中该媒体 DLL 副本的 17 字节标记改为普通 PE 标记。共享 Proton、构建原件、NTDLL、FEX 和其他需要 Wine Unixlib 的库保持不变。不要将此操作应用于桥接库。

```sh
./scripts/build-window-media-probe.sh
python3 -B scripts/window_1080.py install
python3 -B scripts/window_1080.py probe
```

独立探针通过 `LoadLibraryW` 装载媒体库，检查两个 COM 导出和已装载映像 `.rdata` 中补丁专有的字符串。原始 PICO 版本和带内置标记的实验副本均应无法通过实际加载检查。普通 PE 副本应返回 `result=pass`。该检查不启动 Steam 或游戏，不能证明游戏已进入菜单。若本机保留原始媒体 DLL 在 `build/mf/mfmediaengine.dll`，可用 `./scripts/build-window-media-probe.sh --test` 对照两个文件的导出与字符串。
