# Wine 文件属性查询中的第二次目录扫描

**在这个 256 个文件的公开探针里，文件缺失时 Wine 先找普通文件名，再找末尾附加字面问号的重解析点名称。** 两次查找分别打开父目录。主机上直接调用固定版本的 Wine 查找函数，静态目录中省去第二次枚举后，单次负查的 `readdir` 从 518 降到 259。目录允许并发修改时，同一改动会漏掉原实现能看到的条目。现阶段单次枚举只在独占、查询期间不变的合成目录里验证。

## 真机读数

`open-workload.c` 先生成 256 个文件，在同一目录运行 8 轮各 256 次属性查询。下面是两种 PE 架构各自一轮的总计，两份实测 CSV 中的调用次数一致。[探针源码](../tools/probes/open-workload.c) · [实测与复现方式](../tools/probes/metadata-stats.md)

| 每组 2048 次属性查询 | 命中 | fdopendir / closedir | readdir | 其中返回 NULL |
| --- | ---: | ---: | ---: | ---: |
| 精确拼写 | 2048 | 0 / 0 | 0 | 0 |
| 大小写错配 | 2048 | 2048 / 2048 | 267264 | 0 |
| 缺失 | 0 | 4096 / 4096 | 1060864 | 4096 |

缺失时每次负查的 518 次调用恰好等于两轮各读 256 个文件、`.`、`..` 和一次 EOF。错配时平均读 130.5 个目录项，并在找到普通文件时提前返回。记录只有聚合计数，对两次查找目标的归因来自探针、固定源码和下述独立复现。

## 调用路径及缓存

1. `GetFileAttributesA` 转为 UTF-16 后进入 `GetFileAttributesW`，设置 `OBJ_CASE_INSENSITIVE`，调用 `NtQueryAttributesFile`。后者用 `FILE_OPEN`、`open_reparse=TRUE` 解析名字。[kernelbase/file.c](../external/Proton/wine/dlls/kernelbase/file.c#L1756) · [ntdll/unix/file.c](../external/Proton/wine/dlls/ntdll/unix/file.c#L5139)
2. `lookup_unix_name` 先对完整路径尝试精确 `fstatat`。失败则逐分量调用 `find_file_in_dir`，先尝试精确匹配，再根据文件系统大小写能力、8.3 规范、可用的 VFAT ioctl 进入目录枚举。目录项按 Wine Unix 代码页转换为 UTF-16，比较长名，必要时比较合成的 8.3 名。精确和大小写错配的命中都在普通名分支返回。[路径解析](../external/Proton/wine/dlls/ntdll/unix/file.c#L3741) · [普通名查找](../external/Proton/wine/dlls/ntdll/unix/file.c#L3035)
3. 普通名返回 `STATUS_OBJECT_NAME_NOT_FOUND` 后，Wine 在当前分量末尾追加一个字面 `?` 并再次查找。末尾且 `open_reparse` 时直接使用查到的名字。中间分量或需解析目标时，另有 `openat`、重解析点属性及递归解析。即使利用第一次枚举，也必须保留普通名优先、精确标记优先和后续目标解析。[第二次查找](../external/Proton/wine/dlls/ntdll/unix/file.c#L3768) · [重解析点读取](../external/Proton/wine/dlls/ntdll/unix/file.c#L4331)
4. Wine 的 `get_cached_dir_data` 在 `NtQueryDirectoryFile` 的句柄枚举链上。这两次按名字查找各自 `openat`、`fdopendir`、`readdir`、`closedir`。Linux 的 `get_dir_case_sensitivity_stat` 用目录标志及文件系统类型判断大小写能力。VFS 的热缓存可以降低读目录成本，Wine 仍然遍历、转换和比较条目。[句柄缓存](../external/Proton/wine/dlls/ntdll/unix/file.c#L2812) · [Linux 文件系统判断](../external/Proton/wine/dlls/ntdll/unix/file.c#L1255)
5. AOSP Bionic 的 `fdopendir` 校验 fd 并分配一份 `DIR`，`readdir` 消费该流的缓冲，仅在缓冲耗尽时用 `__getdents64` 批量补充。因而 1060864 次是 libc 入口计数。现有记录不能给出内核系统调用次数、物理读盘量或 PICO 厂商 libc 的精确实现版本。[AOSP Bionic 固定版本源码](https://android.googlesource.com/platform/bionic/%2B/216bff9ff33d74fb7f232045799a93b102a4d2a2/libc/bionic/dirent.cpp)

## 单次查询内复用的反例

`bash tests/test-wine-dir-scan.sh` 在 Linux 主机的临时目录构建并运行。它比对固定 Wine 提交 `957ac7cfa4f533fe995b3cccdddf9646b25f16f0` 中的 `file.c`、`env.c` 和 `l_intl.nls`，沿用现有主机构建头文件，直接调用其中的查找函数、UTF 转换和大小写表。测试复现最后一个分量的两次调用，没有运行完整 Wine 前缀。链接期计数仅用于测试程序。[运行脚本](../tests/test-wine-dir-scan.sh) · [对照源码](../tests/wine-dir-scan.c)

对照算法只在第一次完整 POSIX 枚举干净结束、条目均为 ASCII 且没有问号时，对第二个名字只做精确查找。目录中已有异大小写的问号标记、普通名与标记并存、已有 Unicode 标记均走原逻辑，结果吻合。静态缺失的两轮总数为 518，单轮为 259。

反例在第一次枚举完成后，精确检查标记前，创建普通查询 `None000.txt` 对应的异大小写标记 `nONE000.txt?`。第二次精确检查失败，原路径随后枚举找到该条目，复用第一次负结果的算法报缺失。下一次独立查询能看到该条目。这个确定性的交错证明两种实现的可观察结果可以不同。目录 inode、粗粒度时间戳或一次检查与跳过之间的时间差，都不能单独证明可写目录一直稳定。

## 下一次可验证的实验

- 若合成应用自己持有目录且整个测量阶段没有写入者，可以测量单次枚举带来的上限。在同一临时目录布局、同一 Wine 和同一 ABI 下交替跑基线与候选版本，每种至少五次，分开计数轮和原样计时轮。验证精确/错配/缺失命中仍为 2048/2048/0、解析和仍为 3970600000。预期只有缺失阶段降为 2048 次目录流、530432 次 `readdir`、2048 次 EOF。这些是固定布局推算值，真机候选版的耗时仍待测。
- 对一般可写目录，保留第二次观察。一个可单独测试的低风险方向是仅在已知 UTF-8 的第二次查找中，对能证明不以问号结尾的 ASCII 条目跳过 UTF-16 转换和比较，继续按原顺序遍历全部目录项，沿用原精确检查和错误路径。先以同一批普通名、标记与普通文件共存、大小写标记冲突、Unicode、8.3、目录替换和注入枚举错误做差分测试，再测耗时。这种方式预期目录调用次数不变。
- 若要主张更通用的单轮实现，还需要建立目录快照或写入排他性，并验证父目录替换、挂载切换、大小写折叠、真实 VFAT 短名、符号链接、拒绝访问与 EOF 错误、创建/覆盖及中间分量的状态码。当前实验没有该保证，也没有将这组负查耗时外推到其他应用。

## PICO 上的只读资源目录缓存实验

2026-12-24 在 B3110、Proton 11 ARM64EC、Turnip Gen8 V37 上验证。仅在资源目录内容稳定时启用。缓存只覆盖路径中的 `/MSFS2024/Packages` 子树，未覆盖用户目录中的 `StreamedPackages`、下载区和存档。按设备号与 inode 查找，复用前检查 ctime。目录发生变化后，同一进程对该目录回退到 libc。最多保留 4096 个目录，按分配容量合计限制为每进程 16 MiB，不含扫描临时空间、分配器开销和静态表。

首次与 AHB 联用时，Wine 在进入游戏前因 access 递归而退出。Turnip AHB 会包装 dlsym，RTLD_NEXT 的调用起点随之改变。Android 版本改用 dlvsym 直接查找 LIBC 版本符号。回归测试将 AHB 放在目录缓存之前，与游戏的预加载顺序一致。保留系统 DIR 指针，使用真实目录描述符，无需跟踪 close 或 dup2。

### 复测

在已配置好 [PICO Direct](DIRECT_PICO.md) 的独立容器上依次运行。第二行只复制资源包名称，在临时目录创建同名空目录。第三行在 hello_xr 验证结束后、对应 wineserver 仍运行时立即启动 Win32 探针。一次只测一个架构，另一轮可换用 arm64ec。

```bash
bash tests/test-vfs-dir-cache.sh
bash tests/test-vfs-pico.sh
python3 -B scripts/xr_direct.py && bash tests/test-vfs-wine.sh x86_64
```

Win32 探针在独立测试目录生成 256 个清单文件，写完后移入测试目录内的 MSFS2024/Packages。每组调用 GetFileAttributesA 2048 次。下表为 x86_64 探针带 AHB 的一次配对观测，单位毫秒。命中数依次为 2048、2048、0，两轮整数解析校验均通过。

| 查询 | 关闭 | 开启 |
| --- | ---: | ---: |
| 精确匹配 | 34.215 | 34.291 |
| 大小写错配 | 264.860 | 65.896 |
| 文件不存在 | 537.034 | 226.559 |

等待显示和 wineserver 退出后，再运行游戏。启动器校验本地及设备端库的 SHA-256，并核对游戏进程的映射和环境变量。下一次启动省略 `--vfs-cache` 即恢复常规预加载列表。

```bash
python3 -B scripts/xr_direct.py --game-webview --vfs-cache
bash scripts/live-probe.sh watch
```

### MSFS 2024 实测

同一 xuser-4 容器，各取一次 VFSTimings.csv。对照使用前一轮无 CEF 的 WebView 存量会话测试，本轮只增加目录缓存。未控制系统页缓存、联网和后台负载。

| 挂载组 | 前次关闭，秒 | 本次开启，秒 |
| --- | ---: | ---: |
| 1 | 4.4211 | 1.7845 |
| 2 | 0.0086 | 0.0075 |
| 3 | 2.8530 | 2.7305 |
| 4 | 106.5269 | 105.0637 |

第 4 组主执行阶段 95.5221 秒，通知广播 7.9392 秒。前次广播为 9.5633 秒，广播的差值已经大于整组的差值。无法将挂载耗时下降归因于缓存，保留默认关闭。下一轮应单独量化主执行阶段的查找数量与 CPU 开销。

游戏进程已核实缓存、AHB、map_merge_shim 和 DXGI 限制。退出报告记录第 8762 帧进入 WORLDMAP_HOMEPAGE，第 11274 帧进入关闭流程。5 秒采样中可用内存最低 740 MiB，游戏换出峰值 3925 MiB。两次 Ctrl+Tab 后未观察到新的 Direct 运行时日志，空间截图为黑屏，无法验证本次 VR 输出，未飞行。设备端临时开关在测试后移除。详细数据留在本地 build/vfs-cache/。
