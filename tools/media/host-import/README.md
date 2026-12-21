# Adreno Vulkan host allocation 导入探针

探针使用与原始色彩基准相同的 Qualcomm 集成 Adreno 选择规则。Android Vulkan loader 和进程所在环境决定实际使用的 ICD。要验证目标 wrapper，请在已配置该 wrapper 的环境中执行下面生成的 ELF，并用输出中的 `gpu`、`driver` 及可用时的 `driver_id` 和 `driver_name` 确认所用驱动。

在仓库根目录离线构建 Android arm64-v8a、API 28 ELF。

```sh
tools/media/host-import/build.sh
```

产物位于 `build/host-import/host-import`。选择目标头显并等待调试容器中的游戏、Steam 和 Wine 正常结束后，可用同一套色彩转换测试环境运行下列命令。它先核对已验证构建的散列，只在新建的应用私有目录放置该程序。探针进程使用 Turnip Gen8 V37 包装库，不替换容器或系统的库。

```sh
python3 -B scripts/window_color_test.py host-import
```

探针查询 `VK_EXT_external_memory_host`、`HOST_ALLOCATION` 对 storage buffer 的外部内存能力与最小指针对齐。通过后创建一个 4096 字节的 storage buffer，以及满足驱动和主机页对齐要求的私有匿名映射。它报告 buffer 和本次指针各自的内存类型掩码、交集与选中的类型，随后实际导入该映射并绑定 buffer。扩展只支持 dedicated allocation 时会报告不支持，因为 Vulkan 禁止为 host pointer import 指定 dedicated buffer。

| 退出码 | 含义 |
| --- | --- |
| `0` | `result=pass`，自有 host allocation 导入并成功绑定至 storage buffer |
| `3` | `result=unsupported`，当前驱动缺少这条路径所需的能力，输出给出 `reason` |
| `2` | `result=error`，输出给出失败阶段和可用的 `VkResult` 或 `errno` |

通过表示该驱动接受这一小块自有内存的导入与绑定。探针没有提交 GPU 命令，也未测试外部生产者的指针、可见性同步或实际视频缓冲区。
