# AGENTS.md — StratosXR Agent Engineering Guide

This file provides essential architectural context, build commands, ABI pitfalls, and workflow rules for AI coding agents (Antigravity, Claude Code, Codex, Cursor, PICO CLI agents) working in `stratos-xr`.

Read [docs/PORTING_PLAN.md](docs/PORTING_PLAN.md) before making cross-cutting architectural changes.

---

## 1. Mission & Hardware Envelope

**Goal**: Run **Microsoft Flight Simulator 2024 (Steam Win32 / DirectX 12 only)** standalone on **PICO Space Pro** with near-zero-copy OpenXR rendering and hardware Eye-Tracked Quad-Views Foveated Rendering.

* **Compute Puck**: 3nm Snapdragon Elite Spatial Computing SoC (3rd-Gen Oryon ARMv9.3-A CPU with **128-bit SVE2**, Adreno Gen8 GPU), **16GB LPDDR5X unified memory (UMA)**, UFS 4.0, active cooling, tethered via 100Gbps optical link (`<10µs`).
* **Headset**: **PICO Luna co-processor** offloading 13-sensor SLAM and **10ms hardware eye-tracking**, driving dual `3840 × 3552` Micro-OLED displays (45.82 PPD) on **PICO OS 6 (OpenXR 1.1)**.
* **Edition Constraint**: **Steam Win32 build ONLY**. Never target Microsoft Store / Xbox Game Pass UWP/GDK builds (`GamingServices` encrypted XVFS cannot run under Wine/Proton).

---

## 2. Repository Map & Code Hotspots

```text
stratos-xr/
├── AGENTS.md                 # This file
├── docs/PORTING_PLAN.md      # Full architecture, gap analysis, 16GB budget & 4-phase roadmap
├── bridge/                   # StratosXR D3D12 <-> AHardwareBuffer <-> PICO OpenXR glue specs & code
├── configs/
│   ├── msfs2024-uma.dxvk.conf # Mandatory 4GB/5GB DXGI VRAM clamping for 16GB UMA
│   ├── fex-oryon-gen3.json    # Oryon Gen3 FEX TSO relaxation & code cache settings
│   └── container-env.env      # Runtime env vars (VKD3D_CONFIG, XR_RUNTIME_JSON, etc.)
├── patches/                  # Standalone patches (wineopenxr decouple, vkd3d-proton AHB, Turnip Gen8)
├── scripts/sync-submodules.sh # Selective submodule initializer (DO NOT bypass)
└── external/
    ├── WinlatorXR/           # [Owned Fork: changyun233/WinlatorXR @ cmod_bionic]
    │   ├── app/src/main/AndroidManifest.xml          # com.winlator.xr.runtime.Pico declaration
    │   ├── app/src/main/cpp/CMakeLists.txt           # Native targets: winlator, xr, evshim, map_merge_shim
    │   ├── app/src/main/cpp/xr/engine.c              # Host Android OpenXR 1.x instance/session init
    │   ├── app/src/main/cpp/xr/direct.{h,c}          # @winlatorxr.direct socket AHB receiver (:vr_process)
    │   ├── app/src/main/java/com/winlator/xr/        # Pico.java, XrActivity.java, utils/PcvrRuntime.java
    │   ├── app/src/main/assets/                      # Pre-bundled Proton 11 ARM64EC, FEX 2609, vkd3d 3.0.1, Turnip Gen8
    │   └── tools/wxr_bridge/                         # PE (wxr_bridge_pe.c) + Bionic unixlib (wxr_bridge_unix.c)
    └── Proton/               # [Owned Fork: changyun233/Proton @ proton_11.0, NON-RECURSIVE]
        └── wineopenxr/                               # openxr.c, openxr_loader.c, vkd3d-proton-interop.h
```

---

## 3. Git & Submodule Rules (CRITICAL)

1. **NEVER run recursive submodule init on `external/Proton`**:
   `external/Proton` contains ~20GB of desktop sub-submodules (FFmpeg, GStreamer, SteamRuntime, etc.) that are unused on Android Bionic. `.gitmodules` sets `fetchRecurseSubmodules = false` and `shallow = true` on `external/Proton`.
   Always use `./scripts/sync-submodules.sh`:
   ```bash
   ./scripts/sync-submodules.sh --base         # Init WinlatorXR (with OpenXR-SDK & SDL2) + top-level Proton ONLY
   ./scripts/sync-submodules.sh --with-vkd3d   # Shallow-clone external/Proton/vkd3d-proton (Phase 2+)
   ./scripts/sync-submodules.sh --with-wine    # Shallow-clone external/Proton/wine headers (Phase 2+)
   ./scripts/sync-submodules.sh --status       # Inspect commit pointers & disk usage
   ```
2. **Submodule Push Order**:
   Both `external/WinlatorXR` and `external/Proton` point to `git@github.com:changyun233/*.git`. Whenever you commit inside either submodule:
   * Push the submodule branch (`cmod_bionic` or `proton_11.0` / feature branch) to `changyun233/*` **first**.
   * Then stage the updated gitlink pointer in `stratos-xr` and push `origin/main` (`https://github.com/changyun233/stratos-xr.git`), so the superproject never references an unpushed commit SHA.
   * For patches against nested third-party trees (e.g., `vkd3d-proton`, `mesa/turnip`), always export a clean `.patch` into `patches/` as well.

---

## 4. Build Commands & Toolchains

### 4.1 Host Android XR APK (`external/WinlatorXR`)
* **Requirements**: JDK 17, Android SDK `compileSdk 34`, Android NDK `27.0.12077973`, CMake `3.22.1+`.
* **Ensure C++ sub-dependencies (`OpenXR-SDK` and `sdl2`) are initialized first**:
  ```bash
  ./scripts/sync-submodules.sh --base
  cd external/WinlatorXR
  ./gradlew assembleDebug
  ```
*Target ABI is strictly `arm64-v8a`.*

### 4.2 Wine PE ↔ Android Bionic Unixlib Bridge (`tools/wxr_bridge` / `wineopenxr`)
Wine ARM64EC splits bridge libraries into two halves with **different compilers and ABIs** (reference `external/WinlatorXR/tools/wxr_bridge/build.sh`):
1. **PE Half (`.dll` in `lib/wine/aarch64-windows/`)**:
   * Built with **`llvm-mingw`** (`arm64ec-w64-mingw32-clang -O2 -shared`).
   * **MANDATORY BUILTIN STAMP**: `ntdll` will refuse to resolve `__wine_unix_call_dispatcher` (`MemoryWineUnixFuncs`) unless the PE DOS header at byte offset `64` contains the exact 17-byte signature `'Wine builtin DLL\0'`:
     ```bash
     printf 'Wine builtin DLL\000' | dd of=target.dll bs=1 seek=64 conv=notrunc
     ```
2. **Unixlib Half (`.so` in `lib/wine/aarch64-unix/`)**:
   * Built with **Android NDK Clang** targeting **`--target=aarch64-linux-android28`** (must match Proton 11 Bionic unixlibs).
   * Compile with `-fPIC -shared -D__WINESRC__ -DWINE_UNIX_LIB`, include `$WINE_SRC/include`, and link against Proton 11's `$WINE_LIB/ntdll.so -lnativewindow -ldl`.

---

## 5. Hard Architectural & ABI Invariants (Do Not Violate)

### 5.1 Cross-Driver GPU Memory Isolation (`Turnip` ↔ `Qualcomm Proprietary`)
* Inside the Wine Bionic container, `vkd3d-proton` runs on **Mesa Turnip (`Turnip_Gen8_V37`)** via AdrenoTools.
* Outside in `:vr_process` (`com.winlator.xr.runtime.Pico`), Android OpenXR runs on **PICO OS 6's stock Qualcomm driver**.
* **Rule**: Never pass Turnip's opaque `VK_KHR_external_memory_fd` handles directly to `:vr_process`—the stock driver cannot import Turnip-private memory fds.
* **Zero-Copy Path**: Allocate `AHardwareBuffer`, import it via `VK_ANDROID_external_memory_android_hardware_buffer` directly on `vkd3d-proton`'s `VkDevice`, wrap it as an `ID3D12Resource` via `ID3D12DeviceExt1::CreateResourceFromBorrowedHandle` (`external/Proton/wineopenxr/vkd3d-proton-interop.h`), pass the `AHardwareBuffer` once over `@winlatorxr.direct` (`AF_UNIX` `SOCK_SEQPACKET`), and synchronize each frame via `VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_SYNC_FD_BIT` (`SCM_RIGHTS`).

### 5.2 PE ↔ Unixlib Struct Layout & Wineserver Protocol Safety
* **LLP64 vs LP64 Trap**: Windows PE (`arm64ec` / `x86_64`) uses LLP64 (`sizeof(long) == 4`), while Android `aarch64` Bionic uses LP64 (`sizeof(long) == 8`). Every shared struct crossing `WxrBridgeCall` / `UNIX_CALL` or `@winlatorxr.direct` **MUST** use explicit fixed-size types (`uint32_t`, `uint64_t`, `int32_t`, `float`) with explicit padding—never `long`, `size_t`, or raw pointers.
* Bump `WXR_BRIDGE_ABI` (`wxr_bridge.h`) and `WXR_DIRECT_VERSION` (`direct.h`) in lockstep whenever message structs change.
* If calling `SERVER_START_REQ(...)` directly against `wineserver`, verify the request opcode against the installed Proton 11 `win32u.so` binary (e.g., `WXR_REQ_D3DKMT_OBJECT_OPEN=304` in `proton-11.0-2-arm64ec`).

### 5.3 Quad-Views Eye-Tracked Foveated Rendering Is Mandatory
* Dual native `3840 × 3552` is `27.3M` pixels/frame—never attempt full-resolution stereo rendering of MSFS 2024 on mobile silicon.
* Maintain **4-view Quad-Views (`MAX_VIEWS = 4`)**: 2 low-res peripheral views (`~960×888`) + 2 gaze-tracked foveal inset views (`~1440×1440`) driven by **PICO Luna's 10ms `XR_EXT_eye_gaze_interaction`**, paired with in-game **AMD FSR 2/3** and `36→72Hz` / `45→90Hz` depth-guided spacewarp (`XR_KHR_composition_layer_depth`).

### 5.4 16GB Unified Memory (UMA) Survival Rules
* **Always enforce DXGI VRAM clamping** (`configs/msfs2024-uma.dxvk.conf`: `dxgi.maxDeviceMemory = 4096`, `dxgi.maxSharedMemory = 5120`) so MSFS 2024 does not double-count UMA memory as both RAM and VRAM.
* **Never bundle or launch desktop Steam CEF (`steamwebhelper.exe`)** inside the container (~2GB RAM waste); use the APK's native `JavaSteam` downloader and a minimal Steam stub / `-nochatui -nofriendsui -silent`.
* **Never disable `map_merge_shim`** (`app/src/main/cpp/winlator/map_merge_shim.c`), which prevents Wine's 64KB allocations from hitting Android's `vm.max_map_count` ceiling.
* Always request **Exclusive Immersive OpenXR mode** on PICO OS 6 so background Shared Space windows and resident system AI models are suspended.

---

## 6. Verification & On-Device Debugging Checklist

1. **Test incrementally**: Validate D3D12 → `vkd3d-proton` → `AHardwareBuffer` → `:vr_process` changes with a minimal **OpenXR `hello_xr -g D3D12`** binary before testing with full MSFS 2024.
2. **Key diagnostic commands on PICO Space Pro (`adb shell`)**:
   * Bridge & OpenXR logs: `adb logcat -s WxrDirect:V WinlatorXR:V OpenXR:V`
   * Container OpenXR trace (only during active debugging): set `WINEDEBUG=+openxr` in `configs/container-env.env`.
   * Memory pressure & LMKD watch: `adb shell dumpsys meminfo` and `adb shell cat /proc/meminfo` (keep `MemAvailable > 1.2 GB` during flight).
   * VMA map count check for Wine process: `adb shell "wc -l /proc/<wine_pid>/maps"` (verify `map_merge_shim` keeps count well below `/proc/sys/vm/max_map_count`).

## 7. Direct VR and the Sedona cockpit benchmark

* Follow [Direct setup](docs/DIRECT_PICO.md) in the isolated `xuser-4` prefix. Use
  `ANDROID_SERIAL` when USB and Wi-Fi are both connected. Check the device serial
  before deployment. Wireless TCP mode can reset on reboot. Keep host network
  settings, account data, raw logs and headset captures out of Git.
* Run `python3 -B scripts/xr_direct.py` first. Confirm four views, AHB release,
  host draws and clean shutdown. Wait for Wine to exit. For a previously linked
  account, use `python3 -B scripts/xr_direct.py --game-webview`. The blank WebView
  supports session reuse only. If asked to link an account, leave that decision
  to its owner. Keep desktop Steam CEF disabled.
* During authentication, track VFS progress with `bash scripts/live-probe.sh progress`.
  A HangDetector report or 8/22 screen can persist while mounts advance. Select
  Start and confirm the main menu before using `toggle-vr` and `center-vr`.
* Follow [Sedona](docs/SEDONA.md) for a stationary C172 trial. Use
  `scripts/sedona.py` through the app's WinHandler. A separate Wine process
  launched under ADB run-as can return success from SimConnect Open without
  delivering the OPEN callback. Wait for that callback before FlightLoad.
  Use `verify --vr` and confirm the visible cockpit before reporting success.
  Keep the aircraft parked below the flight memory threshold.
* Measure new frames from the change in WxrDirect `drawn` over elapsed time
  within a single session. Repeated submissions can inflate `submitted`.
  Record the game's actual view count and swapchains separately from hello_xr.
  Report static cockpit, menu and dynamic flight results separately.
* See [FEX comparison](docs/FEX_PRIVATE_EXEC.md) before swapping DLLs. Keep
  `oryon-recycle` opt-in. Archive counters after normal exit and sync. Use the
  Wine game PID for FEX counters and the Android PID for process memory. Record
  PSS, SwapPss and system MemAvailable separately. Check GPU recovery logs and
  LMKD evidence before attributing a SIGKILL to memory pressure.
