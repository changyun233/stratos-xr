# Wine 媒体会话关闭回归测试

在已完成 `scripts/build-arm64ec.sh` 的 Linux 工作区，先生成独立的 Wine 副本和 ARM64X DLL，再用 GCC 跑宿主测试。已有对应构建时只运行第二条命令。

```sh
./scripts/build-window-media.sh
./tests/test-window-media.sh
```

测试直接包含 `build/mf/window-current/wine-src/dlls/mfmediaengine/main.c`，使用 pthread 和模拟的 Media Foundation 接口。工作线程持有会话锁，直到调用线程从 `Shutdown` 返回。原同步实现会在该场景下互相等待，测试脚本在 15 秒后以 124 退出。补丁应先返回，再由工作线程关闭会话。

测试重复 1,000 次，每次覆盖锁竞争、工作项入队失败和无媒体源三种情况，同时检查重复关闭、源释放次数及关闭后到达的会话和首帧事件。入队失败和无源时应同步关闭。脚本不访问设备或游戏。

此测试无法确认设备上原先持锁的线程，也未模拟真实解码器、COM 引用计数或系统工作队列。设备诊断可用 `WINEDEBUG=-all,trace+stratosmedia`。需要同时核对关闭完成日志、交互画面和持续出帧。只看到入队日志时，工作队列可能仍被占用。
