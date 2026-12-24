# 4K 硬解之后的 Wine MF 样本

Stratos 硬解插件向可映射的 GstBuffer 写入 NV12。仅凭 GStreamer 的内存类型或 NV12→BGRA 协商记录，无法确定下一级 Media Foundation 变换收到了普通缓冲还是 DXGI 纹理。固定版 Wine 的视频解码 MFT 可通过 sample copier 写入 allocator 分配的纹理。Color Convert MFT 走 wg_transform；独立的 Video Processor MFT 优先尝试 D3D11。这份 PE 诊断在这些接口的成功返回点观察样本，用于决定哪一处拷贝值得进一步测量。[硬解记录](WINDOW_MEDIA.md) · [固定版解码器](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/dlls/winegstreamer/video_decoder.c) · [固定版视频处理器](https://github.com/The412Banner/proton-wine/blob/8bff4069546ee4a41154bdb7157b9adad4f9dee3/dlls/winegstreamer/video_processor.c)

## 从公开源码复建

在仓库根目录运行以下命令。每次执行都会创建独立的 `build/mf-surfaces/run.XXXXXXXX/`。第一条只运行宿主单测，第二条在缓存齐全时离线构建并再次运行单测。

```sh
scripts/build-mf-surfaces.sh --test
scripts/build-mf-surfaces.sh --offline
```

宿主单测依赖 Bash、awk、GNU patch、支持 C11/pthreads/ASan/UBSan 的宿主 C 编译器。它从实际 Wine 补丁中提取同一份观察器，使用合成 COM 对象验证环境开关、尺寸/格式筛选、六个互斥分类、接口引用平衡、LastError、退出尾数和四线程共 4,000 次并发计数。此处禁用了依赖线程枚举的 LeakSanitizer；COM 引用平衡另有断言。这一步无需编解码器或 Wine 运行时。[统计补丁](../patches/wine/mf-surface-stats.patch) · [单测](../tools/media/mf-surfaces/test-observer.c)

完整构建需要 GNU make、tar/zstd、autoconf/automake、Perl、Python 3、bison/flex、pkg-config、宿主 GStreamer 开发包（含 core、audio、video、tag、gl）、LLVM 的 llvm-objdump/readobj，以及支持 ARM64EC 和 x86-64 的 llvm-mingw。默认工具目录为 `build/fibers/toolchain/bin`，可用 `MF_SURFACES_TOOLCHAIN` 指定 bin 目录。既有 window-media Wine 构建使用了不同底树且未启用 GStreamer。本脚本单独 configure `--with-gstreamer`，只构建 PE 目标，宿主开发库用于配置检查。仓库 WinlatorXR 的 WCP 用于校验原版配对，可用 `MF_SURFACES_WCP` 覆盖完整文件路径。需要初始化项目基础源码时使用 `scripts/sync-submodules.sh --base`，本构建不初始化任何子模块。[构建入口](../scripts/build-mf-surfaces.sh) · [Bionic 构建背景](WINE_BIONIC_RUNTIME.md)

`MF_SURFACES_ARCHIVES` 可指向预置公开源码压缩包的目录。脚本也查找 `build/mf-surfaces/cache` 和旧的 `build/media-input-lab/mf-diag`。省略 `--offline` 时可按下表下载缺失的固定归档。directaudio 用于 Wine 全局构建规则生成。

| 源档 | SHA-256 |
| --- | --- |
| [wine-8bff4069.tar.gz](https://github.com/The412Banner/proton-wine/tree/8bff4069546ee4a41154bdb7157b9adad4f9dee3) | `e264dbf7e17ba06a7576a4c81585b7a9f3626c7a38662b9981b004f37e02846b` |
| [directaudio-07ed0c99d603443558b71a7cbf310b19936c155c.tar.gz](https://github.com/The412Banner/directaudio/tree/07ed0c99d603443558b71a7cbf310b19936c155c) | `8901beaaf2229198daae1b020c480196b84f6664667b77e52cf1c5399305dd1e` |

交付位于该次构建的 `artifact/`，包含 `winegstreamer.dll`、`MFSurfaceProbe.exe`、`sha256.txt` 和接口检查清单。两次隔离构建产生了相同探针摘要与不同 PE 摘要，请使用所选构建自己的清单比对实际加载文件。构建核对以下两个 WCP 成员的 SHA-256。另对候选检查 ARM64X、偏移 64 的 Wine builtin 标记、与原件一致的导出名称及序号、常规导入库名称。检查未覆盖全部导入符号、unix call 的参数布局、加载器的实际解析以及设备驱动行为。

| WCP 原件 | SHA-256 |
| --- | --- |
| `lib/wine/aarch64-windows/winegstreamer.dll` | `d77963712bb3ef8d924a28a9418b3a0ae558c05e5e31c2ca4904730a0906c5a6` |
| `lib/wine/aarch64-unix/winegstreamer.so` | `1f16aa3cbabedc84ed312190566132ed84fac85a3fcb2aa3bdf7a8b4ecee29fb` |

## 最保守的私有 4K 对照

1. 宿主只运行上述单测与构建。未来需要验证运行时兼容性时，从同一版容器介质准备可销毁的独立 Wine 运行时、全新测试 WINEPREFIX 和隔离的 wineserver。只放自有探针与合成媒体。核对运行时映射到的 `system32`、builtin PE 和 Unixlib 的实际路径、摘要及文件归属。前缀复制本身不隔离共享运行时；硬链接、符号链接或绑定挂载可能仍指向原文件。保证候选目标在测试树中具有独立 inode，再替换这份**私有副本**的 ARM64X PE。仅设置 WINEDLLPATH 或 WINEDLLOVERRIDES 无法证明 PE 和 unixlib 已正确配对。保留独立树内原有的 Bionic Unixlib、GStreamer、驱动与 loader。
2. 首先用原配 PE/Unixlib 在测试树运行 x86-64 `MFSurfaceProbe.exe`。随后用候选和原配 Unixlib 开两个新探针进程，分别移除环境变量、设置 `STRATOS_MF_SURFACE_STATS=1`。每次确认实际加载的 PE 及 Unixlib 对应所选摘要，再比对退出码和计数。原始探针不读媒体文件，它构造 3840×2160 NV12、显式创建 Color Convert MFT，依次测试普通输入/普通输出、DXGI 输入/普通输出、普通输入/DXGI 输出。后两组要求硬件 D3D11 设备报告 Qualcomm 厂商 ID 0x5143，并逐字节比对第一组的 33,177,600 字节 RGB32 输出。[原始表面探针](../tools/media/mf-surfaces/probe.c)
3. 三轮均应正常退出并报告 `passed=3 hr=00000000`。只有开关开启的候选应输出统计。预期 `color_push/nv12` 三次中两次 no_dxgi、一次 dxgi_other；`color_read/rgb32` 三次中两次 no_dxgi、一次 dxgi_rtv。若加载、计数、像素或退出不符，结束测试进程，丢弃私有运行时与前缀。单纯关闭开关不会恢复加载了错误 DLL 的运行时。无法隔离两套运行时或确认实际加载配对时，结论止于宿主单测和交叉编译。
4. 原始表面正对照通过后，才在同一隔离条件下测试 180 帧、30 Hz 的自有 4K AVC MFReadWrite 夹具。沿用其严格 GStreamer 私有注册表、自有 audio-only 插件及 `STRATOS_CODEC_BINDER=1`，确认注册表检查通过、H.264 唯一解码器为 Stratos、厂商实际选中 `c2.qti.avc.decoder`。核对像素参考、帧数、PTS/时长、EOS、MFShutdown 和启用 GPU 转色时的 Adreno 记录。有硬件错误即判该组失败。复用夹具和验收逻辑时把 loader、prefix、插件路径显式绑定到私有环境；原有远程调度脚本不承担隔离。原 4K SourceReader 未指定 D3D manager，应保留这一条件。该探针只能回答合成路径上的比例。[4K 夹具](../tools/media/mf4k/README.md) · [严格注册表](../tools/media/audio-only/run-strict.sh)

## 采样语义

观察器首次使用时读取进程环境，只有值恰好等于 `1` 才查询 COM 或更新计数。范围限于协商为 3840×2160 的 NV12、RGB32 和 ARGB32。观察器保留调用线程的 LastError，释放查询取得的全部接口引用，避免锁定、映射或跨调用持有样本。自定义消息只包含阶段、格式和累计个数。Wine 或其他插件自己的调试输出另有字段；归档时仅保留 `stratos-mf-surfaces v=1` 消息体。开启期间的额外 COM 查询和日志开销使这一模式适合判定路径，不适合比较帧时。

| stage | 被观察的成功边界 |
| --- | --- |
| decoder_out | 解码 MFT 交付的最终样本，位于可选 sample copier 之后 |
| color_push、color_read | Color Convert MFT 的 wg_transform 输入、输出 |
| vp_wg_push、vp_wg_read | Video Processor 回退到 wg_transform 后的输入、输出 |
| vp_d3d_in、vp_d3d_out | Video Processor 的 D3D11 方法返回 S_OK。上游未检查内部 VideoProcessorBlt 的 HRESULT；到达该分支不能确认 GPU 完成转色 |

每个 stage/format 在首个样本、第 256 次的整数倍和队列销毁有未报增量时报告累计行。单进程取每行最后一次快照；异常终止可使每行最多遗漏 255 次。每行六种分类之和必须等于 n。

| 分类 | 条件 |
| --- | --- |
| no_dxgi | 唯一缓冲的 IMFDXGIBuffer 查询明确返回 E_NOINTERFACE。物理内存来源仍待验证 |
| dxgi_rtv | 同时支持 IMFDXGIBuffer 与 IMF2DBuffer2；取得的 4K B8G8R8A8_UNORM 纹理为 DEFAULT、单样本/层/mip 且带 RTV 标志。未创建视图 |
| dxgi_other | 同时支持上述两接口，纹理描述不同或未取得 ID3D11Texture2D |
| dxgi_no_2d | 支持 IMFDXGIBuffer，IMF2DBuffer2 查询明确返回 E_NOINTERFACE |
| multiple、unknown | 分别为多个缓冲，或没有样本/缓冲、查询失败等无法分类情形 |

在 color/vp 的 wg 输入出现 DXGI 才有依据研究是否存在纹理读回；在输出出现 dxgi_rtv 才有依据研究能否直写最终纹理。单个 COM 接口分类不足以证明该帧发生了拷贝。不同实例共享边界计数，不能逐帧关联。只出现 decoder_out 时，后续转换也可能在同一个 GStreamer 图或其他接口中完成。

## 4K 整帧复制与缺页对照

当前高通解码器返回借用的 NV12 输出。GStreamer 在 `gst_video_decoder_allocate_output_frame` 后逐行复制 12,441,600 字节至其输出缓冲，再归还解码器输出。GStreamer 的 map/unmap 交给该帧的分配器，接口调用次数不能直接换算为内核映射次数。Adreno 计算颜色转换在同一协商期间复用两个已映射的 Vulkan 缓冲。每帧上传 NV12、提交并等待 fence，再复制 33,177,600 字节 BGRA 至 GStreamer 输出。新 Vulkan 缓冲在新转换器或重新协商时创建。 [解码输出](../tools/media/gststratos.c) · [转换器生命周期](../tools/media/color-filter/raw-color.h) · [Vulkan 缓冲](../tools/media/color-vulkan/gpu.c)

MF 媒体源另将 GStreamer 输出复制进普通 `IMFMediaBuffer`。原路径对每帧申请该对象及其对齐堆内存，普通 `Lock` 只返回指针。 `--mf-pool` 限于媒体源协商出的 3840×2160 NV12/BGRA 且长度精确匹配的缓冲。对象归还后可复用后备内存，每帧复制、GStreamer 输出分配及解码器生命周期仍按原路径执行。独立的 DXGI 表面在需 CPU 锁定时可能使用暂存 D3D11 纹理。Wine 每个缓冲最多建一次读回纹理，每次锁定可发生复制和 Map/Unmap。要判断该分支是否是游戏实际代码路径，需要先核实样本类型与映射调用。 [MF 缓冲池](../patches/wine/window-mf-pool.patch) · [Wine 媒体源](../external/Proton/wine/dlls/winegstreamer/media_source.c) · [Wine MF 表面](../external/Proton/wine/dlls/mfplat/buffer.c)

独立 Linux 探针将完整合成帧写入目标，固定同一拷贝、节拍与校验值，只改变后备缓冲生命周期。三轮各有 3 帧预热及 1 秒测量，每个模式独立进程。Copy 循环执行固定帧数，以 `CLOCK_MONOTONIC` 的绝对睡眠目标限制到 24 或 60 帧/秒。表中实测墙钟约 1 秒。宿主使用 4 KiB 基础页和默认 THP `always`，`anon4k` 仅对本探针匿名映射禁用透明大页。所有组 major faults 为零。

| 合成帧 | 复用 minor/s | malloc/free minor/s | 匿名重映射 minor/s | 4 KiB 匿名重映射 minor/s |
| --- | ---: | ---: | ---: | ---: |
| 4K BGRA 24 帧/s | 约 2 | 约 2 | 10,442 | 194,402 |
| 4K NV12 60 帧/s | 约 2 | 约 2 | 28,982 | 182,282 |

逐帧首次写入新的 4 KiB 页足以产生约 18–19 万次 minor faults/s。宿主普通 malloc/free 在预热后重用了页面。此轮没有运行 Wine、Adreno、解码或游戏，因此只验证量级和内存生命周期的关系。③ 在高缺页阶段的后备缓冲生命周期尚待实测。若用 `--mf-pool` 对照，应保留同内容与同硬解、同转色，分段保存程序缺页、池 hits/misses/evict、实际解码与转色帧数。该选项同时装载补丁 PE，应另核对运行前后的原版 PE、候选和配套 Unixlib 摘要。 [宿主探针](../tools/media/mf-page-fault-probe.c)

```bash
mkdir -p build/mf-page-fault-probe
cc -O2 -std=c11 -Wall -Wextra -Werror tools/media/mf-page-fault-probe.c \
  -o build/mf-page-fault-probe/probe
for repeat in 1 2 3; do
  for format in bgra24 nv12-60; do
    for backing in reuse heap anon anon4k; do
      build/mf-page-fault-probe/probe "$format" "$backing" || exit 1
    done
  done
done
bash tests/test-mf-page-fault-probe.sh
```

从干净工作区复建候选使用 `bash scripts/build-mf-pool.sh --offline`。该脚本需要已缓存并通过摘要校验的 Wine 与 directaudio 源码压缩包，以及 WinlatorXR 子模块中的 Proton WCP。可用 `MF_POOL_ARCHIVES` 指定源码缓存目录。归档来源和摘要见上文构建依赖表。脚本将 PE 写入打印的 `build/mf-pool/run.*/artifact/`，不更新既有候选指针。无本地指针时，在获准启动命令前设置 `STRATOS_MF_POOL_ARTIFACT` 为该次 `stratosmfpool.dll` 的绝对路径，Direct 仍要求与已验证候选摘要相同。以上源码输入、工具链、忽略的本地归档及二进制产物均由各自构建流程提供。

Direct 的 `--mf-pool` 部署先在空闲 xuser-4 核对原 PE 和 Unixlib，为原 PE 创建只写一次的摘要核验备份，再准许候选 PE 原子换入。启动脚本保留原硬解、转色及内容设置。正常结束、完成同步和 Wine 退出后，独立命令可核对候选、对拷 Unixlib 和备份，再仅恢复这一份 PE。已有其它媒体方案的 PE 会拒绝，原配置启动路径保持现行行为。此命令的文件校验与进程空闲只证明可安全执行这次受管文件替换。游戏退出本身依赖独立的正常退出证据。

```bash
python3 -B -m scripts.direct_mf_pool verify-stock
# 在已授权的独立 Direct 试验使用已有启动命令，唯一增加 --mf-pool
# 等待正常退出、同步完成与 Wine 空闲
python3 -B -m scripts.direct_mf_pool verify-active
python3 -B -m scripts.direct_mf_pool restore
python3 -B -m scripts.direct_mf_pool verify-stock
```

运行前按 Direct 流程指定 `ANDROID_SERIAL`，并保存每次摘要结果和对应设备试验编号。该实施已运行宿主文件系统测试，并在设备轮 ⑥ 验证候选、恢复到原版、再次核对原版的三次摘要。

### ⑥ 的池计数验收

三份脱敏快照分别含 0、124 和 173 条有效标记。最初的挂载后快照有两条 4K NV12 关闭报文，分别为命中／未命中 1／1、7,454／1。游戏正常退出后的快照有三条关闭报文，分别为 1／1、2,090／1、7,456／1，淘汰均为零。最大单条报文对应 7,457 个计数请求，命中占 99.9866%。跨快照的 7,454 与 7,456 是两次观测，无法按帧数求增量或判断是否为同一实例。没有 4K BGRA 池报文，无法从本档判断 BGRA 缓冲是否申请。 [⑥标记复算](../build/direct-game-mf-pool.pvW04oe7/mf-markers-audit-complete.json)

每个符合格式的媒体流在启用时建立自己的新池，随后在流停止、重设、EOS 或销毁时关闭。计数在实例内累计。首次请求、每触发 64 请求及关闭时会尝试写标记，打印前会重新取一次计数。源码在输出前释放锁，因此并发报文可以交错或重复，也可能在打印时已经进入关闭状态。同格式多池没有日志实例 ID。复算将相同标记元组视为重复证据，保留单条最大命中报文以及所有不同的关闭状态报文。缺少某个周期报文不补推，只有开放报文时也不推断结束。多个关闭报文和多份轮询快照均不累计成同一条帧计数。

`hits` 表示取到空闲的内部媒体缓冲且成功重置长度。 `misses` 在实际新建缓冲之前增加。`evict` 可以来自没有空槽时释放归还缓冲，也可以来自缓冲长度重置失败。长度或格式不匹配、池未启用、包装对象分配失败等路径可直接走旧分配路径，该回退量没有记录。关闭报文说明逻辑池关闭，后端包装的最后一次引用释放有独立生命周期。命中率分母因此只涵盖报文计数请求，不能用于换算进程帧数、实际回退或缺页收益。 [池实现和状态生命周期](../patches/wine/window-mf-pool.patch)

```bash
run=build/direct-game-mf-pool.pvW04oe7
python3 -B -m scripts.mf_pool_markers "$run/mf-markers-early.txt" \
  "$run/mf-markers-post-vfs4.txt" "$run/mf-markers-after-close.txt"
```

退出后恢复应分别确认两项。受管 `scripts.direct_mf_pool restore` 从 Direct 私有的 `winegstreamer.before` 核验并原子恢复原版 PE，随后核验目标和 Proton 原 Unixlib；它只替换这个文件。试验快捷方式的摘要和原字节另行恢复，否则可能保留 `STRATOS_MF_POOL` 与私有 `WINEDLLPATH`。受管命令不会覆写未知版本或活动 Wine。⑥ 的关闭后记录分别确认候选摘要、候选到原版摘要的切换、原版摘要复核，以及独立的原快捷方式字节一致和 UserCfg 恢复。 [设备 PE 与配置恢复](../build/direct-game-mf-pool.pvW04oe7/restoration.txt) · [设备快捷方式恢复](../build/direct-game-mf-pool.pvW04oe7/shortcut-restoration.txt) · [Direct PE 切换守卫](../scripts/direct_mf_pool.py)

池是否适合默认取决于独立的同内容复测。优先保留同一版本、画质、调度路径及整个解码和转色流程，做至少两组交错顺序的未池化/池化对照。除核对池实际命中外，需看到同阶段整进程和相关线程缺页或 CPU 的下降超出试验波动，且首帧、内容与帧序、内存峰值、Start 与可交互菜单、正常退出和恢复均通过。若仍有后段删失，只能判断已观测区间，保留该池为可选诊断。
