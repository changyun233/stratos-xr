# paced WSI 显存余量观测

候选采用 **would-wait 观测**。公开 DXVK 的
`DxgiSwapChain::ResizeBuffers1` 持有 `m_lockBuffer` 调用
`ChangeProperties`。vkd3d 的该入口会重新申请用户后台缓冲，经
`d3d12_resource_create_committed` 到达普通直分配。输出尺寸和格式可使
申请达到 16 MiB，因此即使分配局部的 `budget_lock` 已释放，也无法保证
这条公共路径上的新增等待处于锁外。候选只加一次预算观测，实际新增等待
为 **0 ms**。[DXVK 调用点](../external/Proton/dxvk/src/dxgi/dxgi_swapchain.cpp:433) ·
[vkd3d 源码](../build/window-paced-wsi/src/libs/vkd3d/swapchain.c:1109)

## 计数与输出

- 用同一普通 paced WSI DLL 的显式变量
  `VKD3D_WINDOW_HEADROOM=1` 开启观测，仍需原有
  `VKD3D_WINDOW_PRESENT=1` 和 `VKD3D_WINDOW_PACE=1`。
  使用 `VKD3D_DEBUG=info` 读取本诊断行。
- 每设备独立累计符合条件分支的普通直分配尝试字节，计至 2816 MiB。
  小笔申请也推进累计。单笔至少 16 MiB 且其累计区间与
  `[1536,2816)` MiB 相交时产生一条记录。宿主指针导入、Win32 句柄
  导入和 `NO_FALLBACK` 分块分支都绕过新增观测。
- 原预约锁内仅追加定长整数记账。释放锁并完成原有节流后，在原
  分配调用前查询一次支持 `VK_EXT_memory_budget` 的单堆设备 heap 0。
  预算有效时计算 `max(0, budget - usage)`。缺扩展、缺查询函数、
  堆不匹配或预算为零或越界均按数据不可用处理。查询和诊断日志都
  在 vkd3d 预算锁外。96 MiB/s 原节流、着色器缓存键、导入、分块、
  渲染和同步使用原实现。
- `headroom_bytes < size_bytes + 256 MiB` 时记为 `would_wait=1`。
  进程范围的原子计数最多记录 3000 ms 假想首步请求，每笔最多记录
  100 ms。计数耗尽后继续输出条件是否成立。观测模式没有后续的
  100 ms 复查，因此也不能从该计数推导单笔会请求多少后续等待。

例如这条假想记录表示 heap 0 有效余量约 256 MiB，某笔 16 MiB
申请会触发首步等待条件。

```text
Window allocation headroom: sample=2 before_bytes=1610612736 size_bytes=16777216 budget_known=1 headroom_bytes=268435456 would_wait=1 would_request_ms=100 wait_ms=0.
```

`budget_known=0` 时 `headroom_bytes=0` 是占位符。线程并发可能使
日志顺序与原预约顺序不同，`sample` 保留同一设备的预约顺序。预算
是 Vulkan 驱动的估算。项目保存的本地 Turnip 源码显示该驱动根据
全局可用内存估算单堆预算，余量与 Android 的内存压力和回收没有固定
对应关系。[Turnip 查询实现](../build/turnip-pressure-review/tu_device.cc:2141) ·
[观测依据](../build/pace-eval/TAIL.md)

## 离线复建与检查

```sh
bash tests/window-headroom/test.sh
bash tests/test-window-pace.sh
bash scripts/build-window-headroom.sh
```

脚本核对普通 paced WSI DLL 的 SHA-256，复制其源码，在新
`build/window-headroom-*` 目录应用补丁。离线 Meson 通过复制基线的
固定构建头和版本头获取相同缓存键，脚本逐字比较生成的头文件。
ARM64EC 导入、导出、对齐、窗口标记及固定 SHA 一并校验。

宿主运行实际诊断函数和模拟 Vulkan 预算回调，覆盖查询位置、区间
边界、算术饱和、256 MiB 精确边界、扩展不可用、预算越界、单行输出及
多线程影子额度。ASan、UBSan 与原节流自测均通过。原节流的请求和
实际等待仍按原有配置运行。此轮只做本机验证。

候选 SHA-256
`7a9b384356d9d227fec1d252170ac1f7509b71af4393226b65d35752d59ec630`。

[增量补丁](../patches/vkd3d-proton/window-headroom.patch) ·
[ARM64EC 候选](../build/window-headroom-WgprvOn3/d3d12core.dll)
