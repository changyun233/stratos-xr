# 文件元数据探针

`open-workload.c` 在工作目录创建 256 个合成清单。每轮各执行 2048 次大小写完全一致、大小写错配和缺失的 Win32 属性查询，并校验命中数与整数解析结果。默认运行只输出阶段用时。开启 Bionic 计数时，PE 在各文件查询循环前后通过共享页标记阶段。

```sh
./scripts/build-metadata-stats.sh
python3 -m unittest discover -s tests -p test_metadata_stats.py
```

使用已有的 NDK 27 和 llvm-mingw。产物位于 `build/metadata-stats/`，包括 `open-x86_64.exe`、`open-arm64ec.exe` 和 `libstratos_metadata.so`。实物 Bionic `ntdll.so` 的 SHA-256 是 `363d49bc29490391274b055145efb94522ca8d65968f7741d954d4d002b9eee2`。用 `llvm-readelf --dyn-syms --wide` 核对其导入和观察库的十个 `LIBC` 导出。

在独立实验前缀中，选一个 Wine 可访问的私有工作目录，只通过以下入口直接启动公开探针。替换为该前缀的绝对路径，保留现有 Wine 环境。先运行一次不带库的探针作观察开销对照，再分别运行两个版本。

```sh
/path/to/wine64 /path/to/open-arm64ec.exe
sh /path/to/metadata-run.sh /path/to/wine64 /path/to/libstratos_metadata.so /path/to/open-arm64ec.exe
```

启动器限制两个探针的文件名，执行 Wine 时传入显式 Unix PID 和一个新建的 0600 计数文件描述符。文件名打印到控制台。只在探针正常退出、阶段操作数和命中数核对成功后，将对应文件交给主机解析器。

```sh
python3 scripts/metadata_stats.py /path/to/.stratos-metadata.XXXXXX
```

每行给出一个阶段、一种 libc 调用、进入次数、负返回值或空指针次数、实际计时次数、已计时调用的纳秒总和。每 64 次抽样一次，含首次调用。对于 `readdir`，空指针计数包含正常 EOF。计数只覆盖该 Unix PID 中经过这十个动态符号的调用；直接系统调用与 Wine 服务进程在覆盖范围之外。计时为受调度影响的抽样墙钟时间。三个阶段与其间的目录创建、解析及清理分开。输出文件无路径参数、文件数据、指针或线程明细。

主机 Proton 10.0 的 glibc 对照中，三阶段各有 2048 次公开属性查询，`readdir` 次数依次为 0、267264、530432。最后一组含 2048 次 EOF。混合与缺失两组各观察到 2048 次 `opendir`。

## PICO Space Pro 设备数据

2026-12-22 01:45:55–01:46:00，独立探针使用 Proton 11 ARM64EC 和原有的 Winlator 环境。Steam 和游戏均已关闭。每种架构先运行一次原样探针，再运行一次带计数的探针。两个架构的命中、解析校验和调用次数相同。时间单位为毫秒。此处的单次时间用于估计观察开销，不用于判断游戏加载速度。

| 2048 次查询 | x64 原样 / 计数 | ARM64EC 原样 / 计数 | fdopendir | readdir | 包含的空返回 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 精确 | 35.627 / 31.984 | 32.103 / 30.486 | 0 | 0 | 0 |
| 大小写错配 | 235.657 / 230.434 | 227.434 / 233.462 | 2048 | 267264 | 0 |
| 文件缺失 | 468.441 / 491.621 | 464.708 / 476.472 | 4096 | 1060864 | 4096 |

缺失时每次调用平均有 518 次目录项读取。这个数字与先查普通名称、再查带问号的 Wine 重解析点名称时各扫描一次 256 个文件、两个特殊目录和 EOF 相符。计数本身不记录目录或名称，不能识别两次扫描的对象。两端 Wine 版本和 ABI 不同，不能仅凭差异断定 Bionic 造成额外扫描，也不能直接省去第二种名称的查询。

在 Android 的 mksh 下，控制器预加载库会把初始化横幅写入外部命令的标准输出。为避免横幅进入临时文件名，启动器仅对 `mktemp` 和 `truncate` 两个工具清空预加载环境。实际 Wine 进程保留原始预加载链。另需在最终 `exec` 上附带描述符 9，单独的 `exec 9<>` 在这台设备上未将描述符传递到被测程序。
