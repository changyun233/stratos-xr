# Dawn 42 的 Bionic Wine 构建来源

**可以为 11.0-2-arm64ec-7 做同源 A/B 构建。** WinlatorXR 随附的 WCP 指明底包是 The412Banner 的 Proton 11.0-2。直接流式读取作者发布的 SDK28 ARM64EC 归档，四个核心组件逐项与 Dawn 42 匹配，项目留存的 Bionic `ntdll.so` 也匹配。本机已有足够材料复核来源和候选补丁的函数上下文；完成独立 Bionic 重建仍缺下表中的指定依赖。本次只做读取与比对。[作者发布](https://github.com/The412Banner/proton-wine/releases/tag/build-p11-20260821) · [Dawn 42 随附 WCP](../external/WinlatorXR/app/src/main/assets/contents/proton-11.0-2-arm64ec-wxr-vr.wcp)

## 二进制与来源

| 两个 WCP 中的相同成员 | 字节 | 两边实算的 SHA-256 |
| --- | ---: | --- |
| `lib/wine/aarch64-unix/ntdll.so` | 593512 | `363d49bc29490391274b055145efb94522ca8d65968f7741d954d4d002b9eee2` |
| `lib/wine/aarch64-windows/ntdll.dll` | 1769472 | `93de8cc20492f4d69f28e1e0bf02e7b902d86f9680a4f6b4591273a72f30dbe7` |
| `lib/wine/aarch64-unix/win32u.so` | 1990312 | `0aff7b692d9a9317a4e05c116460ebaaec99daad4de9e084c504e695216ad78e` |
| `bin/wineserver` | 841168 | `3f2409da2b09827708e5f7056b0e10b802f24473874ab3082b3cd04b0425538b` |

WinlatorXR 提交 `39b270c6401a69e7c28ea6ffd61de3dbac9e9b1e` 的 WCP 整包实算 SHA-256 为 `195dc1e6e54dcf433d069eea569946f8170a740140a52d5dd4d44c6f206e5d1c`。其 `profile.json` 的 `versionCode=7` 描述的是 WinlatorXR 桥接层更新，包中还含 ICU 和前缀配置。作者底包名为 `proton-11.0-2-arm64ec-sdk28.wcp`，官方清单给出的整包 SHA-256 为 `23ae9d8ff61b4a3fc619bffc3e6ba810e89cb33bb319af29f8e4320e59f3259d`。发布标签 `build-p11-20260821` 指向 The412Banner 提交 `8bff4069546ee4a41154bdb7157b9adad4f9dee3`，其 Valve Wine 基底为 `dc26e61847081a1b5cb0733dc30feba6ee575482`。[官方资产清单](https://api.github.com/repos/The412Banner/proton-wine/releases/tags/build-p11-20260821) · [固定标签](https://api.github.com/repos/The412Banner/proton-wine/git/ref/tags/build-p11-20260821) · [Valve 基底](https://github.com/ValveSoftware/wine/commit/dc26e61847081a1b5cb0733dc30feba6ee575482)

从仓库根目录可只读复核本机留存的 ELF、WCP 成员与包描述。

```sh
wcp=external/WinlatorXR/app/src/main/assets/contents/proton-11.0-2-arm64ec-wxr-vr.wcp
sha256sum "$wcp" build/window/wine-bionic/ntdll.so
tar --zstd -xOf "$wcp" lib/wine/aarch64-unix/ntdll.so | sha256sum
tar --zstd -xOf "$wcp" profile.json
readelf -n -d build/window/wine-bionic/ntdll.so
```

原始 ELF 是剥离符号的 AArch64 共享库，Android note 指明 API 28 和 NDK r27d（13750724）。其 SONAME 为 `ntdll.so`，直接依赖 `libdl.so`、`libc.so`，RUNPATH 为 `/data/data/com.termux/files/usr/lib`。这些是重建时可进一步复核的身份信息。Unix 调用表、PE 和 wineserver 请求布局仍应来自同一棵源码树。

## 官方构建链与本机缺口

| 项目 | 作者 SDK28 工作流 | 当前本机 |
| --- | --- | --- |
| Wine 树 | The412Banner `8bff4069…`，含 Android 与 ARM64EC 改动 | 检查过的本地 Wine 仓库不含该提交；`external/Proton/wine` 当前为 `957ac7cf…` |
| Unix 编译器 | Android NDK `27.3.13750724`，`aarch64-linux-android28-clang`，`-O2 -g0` | 项目 SDK 有 `27.0.12077973`，未发现所需 r27d |
| Termux 构建依赖 | `GameNative/termux-on-gha` 发布 `build-20260218` 的 `termuxfs-aarch64.tar`；另构建源码内的 Android SysV SHM | 项目构建目录与工作流预期路径中未找到该归档或工作树 |
| PE 工具链 | `bylaws/llvm-mingw` 的 `20250920` UCRT；`--enable-archs=arm64ec,aarch64,i386` | fibers 使用 `mstorsjo/llvm-mingw` 的 `20260922`。已有 Wine 配置面向 PE 工作，未选择 Bionic host |

作者在 Ubuntu 24.04 上按顺序生成 configure、构建宿主 wine-tools、构建 SysV SHM，再由 `build-step-arm64ec.sh` 配置、编译、安装和 strip。工作流使用部分动态输入，例如 Ubuntu 包与从 `main` 下载的 prefixPack。比较 ELF 时还需注意其中嵌入的构建机绝对前缀。建议将这套流程放在独立临时构建环境中；初次重建的身份要用实际产物检验。[固定 SDK28 工作流](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/.github/workflows/build-proton-sdk28.yml) · [ARM64EC 编译脚本](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/build-scripts/build-step-arm64ec.sh)

## 页表候选的适用性

目标提交 `dlls/ntdll/unix/virtual.c` 的实算 SHA-256 为 `132721b7e863a4e821d090c8ac777e6f7c1d875b2d71e10bc84265aa10ea2051`。现有补丁唯一 hunk 的旧侧六行在目标文件中连续、逐字、唯一匹配，起始行为 2081。离线差分脚本抽取的 11 个函数定义也逐一定义全文相同，包含 `set_vprot`、`mprotect_range`、`mprotect_exec`、权限换算与页表读写函数。脚本目前固定到仓库 Valve 修订，这项比对解释了现有函数级证据能覆盖哪些代码。Bionic 运行时及并发行为仍需要独立实测。[固定目标源码](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/dlls/ntdll/unix/virtual.c#L2042) · [候选补丁](../patches/wine/virtual-set-vprot-uniform.patch) · [离线函数差分](../tests/test-wine-vprot-uniform.sh)

快速分支位于 `set_page_vprot` 统一写完页表之后，仅适用于主机页与客体页同大、起点和长度对齐、范围超过一页且不涉及写入追踪的情况。此时原循环逐页读回相同值，最后对同一地址和长度调用一次 `mprotect_exec`。候选将同一 `get_unix_prot(vprot)` 传给这个原有函数，保留其实际 `mprotect` 调用、原有重试路径和错误返回。该项等价性依赖原函数处理期间范围的页表状态保持稳定。在 16 KiB 主机页、4 KiB 客体页的组合下，该分支不会命中。[页表写入](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/dlls/ntdll/unix/virtual.c#L1340) · [原始保护调用](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/dlls/ntdll/unix/virtual.c#L2023)

## 独立 A/B 的边界

1. 先在同一工具链构建未改的 A，再用唯一的页表补丁构建 B。记录源码、依赖、编译参数、实际主机页大小和两份产物的哈希。若 A 逐字节匹配上面的发布 ELF，可直接建立发布版基线；若有差异，先定位路径、工具链或配置差异，再将结论限定为已核验的自建 A/B。单凭 SONAME、Android API 或函数导出数无法确认私有 ABI。
2. 为 A 和 B 分别提供完整 Wine 安装目录、一次性前缀及该目录对应的 wineserver。保留同样的 Dawn 配套资源、PE DLL、FEX 版本和设置。Unix `ntdll.so` 在运行时安装目录下，只更换 `WINEPREFIX` 还会使用共享安装库。验证实际加载路径、库哈希和服务端身份之后，再让自有公开探针开始计时。
3. 先复核返回码、保护变更前后状态及实际保护调用的地址、长度、权限与错误；再测同一合成负载的 CPU 和墙钟。含例外路径的对照可沿用已有的 4 KiB/16 KiB、写入追踪、非对齐和错误返回用例。报告保留主机页大小与候选命中数。回退使用原安装目录和原前缀，诊断产物留在各自测试目录。[现有用例](../tests/wine-vprot-uniform.c)

## PICO 上的页保护对照（2026-12-24）

执行 `bash tests/test-wine-vprot-uniform.sh` 和带 `--android` 的版本。前者在主机通过 49,159 项对照，后者用 NDK 27 生成 `build/vprot-android/compare`，在设备上每轮同样通过。计时部分单独提取无统计钩子的函数体，使用真实 mprotect，对 4 KiB 同权限页交替设置只读和读写。每轮一万次，按线程 CPU 时间计，预热两轮后交替测量两版各四轮。仅对临时 shell 测试程序使用 taskset，掩码依次为 20、80、80、20、80、20、20、80。每格为 16 次测量的中位数，单位 ns/次。

| 页数 | CPU 5 原版 → 补丁 | CPU 7 原版 → 补丁 |
|---|---:|---:|
| 1 | 492.5 → 498 | 509.5 → 522 |
| 8 | 546 → 489 | 551 → 508.5 |
| 64 | 968 → 502.5 | 844.5 → 511 |

64 页节省约 48% 和 39%，单页无收益。正常启动的既有样本中 0 / 405 命中该路径，尚无同源 Bionic 运行时的整轮 A/B 数据。保留候选补丁，暂不部署。CPU 7 对优化后负载也没有显示出稳定优势。
