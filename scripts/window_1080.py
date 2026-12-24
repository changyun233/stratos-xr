#!/usr/bin/env python3
"""Prepare the opt-in, native-resolution window benchmark on the isolated PICO."""
import argparse
import json
import re
import subprocess
import sys
import time

if __package__:
    from .window_fex import APP, BASE, DESKTOP, DRIVE, FEX_COLLECT_ENV, EXEC_ENV, PROFILE_ENV, require_new_profile, HOME, ROOT, WINDOW, check_build, helper_profile, private, sha, stage
    from .window_fex import shortcut as probe_shortcut
else:
    from window_fex import APP, BASE, DESKTOP, DRIVE, FEX_COLLECT_ENV, EXEC_ENV, PROFILE_ENV, require_new_profile, HOME, ROOT, WINDOW, check_build, helper_profile, private, sha, stage
    from window_fex import shortcut as probe_shortcut

SAVE = HOME + "/.window-1080"
SYSTEM32 = DRIVE + "/windows/system32"
LOCAL_PREFIX = f"""
for dir in {HOME}/.wine {DRIVE} {DRIVE}/windows {SYSTEM32}; do
    test -d "$dir" && test ! -L "$dir" || exit 1
done
"""
CFG = DRIVE + "/users/xuser/AppData/Roaming/Microsoft Flight Simulator 2024/UserCfg.opt"
ENTRY = DESKTOP + "Stratos1080.desktop"
SWAPCHAIN_IMAGES = b"VKD3D_SWAPCHAIN_IMAGES"
TRAY_SHA256 = "e7001bf78e4b7f3d0c8d7c9098027abd4d45886ef4caf6de25f9151753a3f802"
CLOCK_TRAY_SHA256 = "838750bd4c2ed819781684e521782ccc80d4cc316b3d06df0de11059b996e4b0"
PREVIOUS_MEDIA = "8f3aab19c57195bbd80d4010f638e5ce7f42b6b15c29345feab9fac3211462ed"
PACE_WSI_SHA256 = "2a1be4935f3318211e4ee648484f3c3f9cf01b021f6b5f88091178806f97f276"
ALLOC_STATS_SHA256 = "04877b0c4d7ddfe3a86b43e6b51ffddadb67d1aaa490228c604a2256854c3c6b"
ALLOC_STATS_MARKER = b"VKD3D_WINDOW_ALLOC_STATS"
SCRATCH_STATS_SHA256 = "00cfa5c3397e5a09283f342bc60e8d2c9074db89146c09fca7e2e88acf078f9c"
SCRATCH_STATS_MARKER = rb"C:\stratos-xr\window-scratch-"
CMDPOOL_TRIM_SHA256 = "35be216bca167d5ac4058a0988c6764ac082154e001c19ead8c5a4ff2aaf36a7"
CMDPOOL_TRIM_ENV = b"VKD3D_WINDOW_CMDPOOL_TRIM"
TEXTURE_SHADOW_SHA256 = "df2e4658f0ce0dcb2cec85bb4539c0867006338f6a03f167c6e533d5a13da5ca"
TEXTURE_SHADOW_ENV = b"VKD3D_WINDOW_TEXTURE_SHADOW"
PACE_2816_SHA256 = "810315fe0c350ae5025d08b115945b6b0e3565465584debb278a5fcf299cf0ca"
PACE_TAIL_SHA256 = "162094c456608f26041cf89d6907bc073fd454c167fc44d0ef154cc23be64f28"
GPU_QUEUE_SHA256 = "d7b96db907082cca122ad4bdd1f95409581dd1875a8035658166db6b1a2b20b8"
GPU_QUEUE_MARKER = b"VKD3D_WINDOW_GPU_QUEUE"
PACE_SHA256 = "a4244e04d575e7f4c6b880cd79e8c498a01ad62e0da151f976096952b0b92e62"
WSI_SHA256 = "c7a1579bfaec509f7464209b8263522bc0bd5cc7e5cdeb47e0db09caeabaa1d1"
LIBS = {
    "mfmediaengine.dll": ("mf/window-current", "e2ae05241e02fc28e8c9571bf50f95a7ca75de3f2768a3b4aa2e9233aecf4b88"),
    "d3d12core.dll": ("window-present", "edee50490736cc3d5ef3283643be5af6bdedf13f5e234d29287c31656e6f533d"),
}
VIDEO = {
    b"Resolution": b"1920 1080", b"FullScreenResolution": b"1920 1080",
    b"FullscreenBorderless": b"1", b"PrimaryScaling": b"1.000000", b"SecondaryScaling": b"1.000000",
    b"DynamicSettings": b"0", b"FrameGeneration": b"NONE", b"FrameLimiter": b"0",
}


def profile(data):
    lines = data.splitlines(keepends=True)
    if not lines or lines[0].strip() != b"Version 66":
        raise ValueError("Unknown UserCfg version")
    seen = set()
    section = False
    for i, line in enumerate(lines):
        if line.strip() == b"{Video":
            section = True
        elif line.strip() == b"}":
            section = False
        elif section:
            match = re.fullmatch(rb"([ \t]*)(\w+)([ \t]+)(.+?)([ \t\r\n]*)", line)
            if not match:
                continue
            key = match[2]
            if key in seen:
                raise ValueError("Duplicate video option")
            seen.add(key)
            if key == b"AntiAliasing" and match[4] != b"TAA":
                raise ValueError("Expected existing TAA profile")
            if key in VIDEO:
                lines[i] = match[1] + key + match[3] + VIDEO[key] + match[5]
    if not set(VIDEO).union({b"AntiAliasing"}) <= seen or section:
        raise ValueError("Incomplete video section")
    return b"".join(lines)


def environment_keys(fields):
    keys = set()
    for field in fields:
        key, separator, _ = field.partition(b"=")
        key = key.upper()
        if not separator or not key:
            raise ValueError("Invalid environment setting")
        if key in keys:
            raise ValueError("Duplicate environment setting")
        keys.add(key)
    if keys.intersection({EXEC_ENV, PROFILE_ENV, b"FEX_PROFILESTATS"}):
        raise ValueError("Existing FEX profile override")
    if b"VKD3D_FRAME_RATE" in keys:
        raise ValueError("Existing VKD3D_FRAME_RATE override")
    if SWAPCHAIN_IMAGES in keys:
        raise ValueError("Existing VKD3D_SWAPCHAIN_IMAGES override")
    return keys


def check_turnip_options(fields, *, prefer_sysmem=False):
    for field in fields:
        key, _, value = field.upper().partition(b"=")
        if key == b"TU_AUTOTUNE_ALGO":
            raise ValueError("Existing Turnip algorithm override")
        if prefer_sysmem and key in {b"TU_AUTOTUNE_FLAGS", b"TU_DEBUG_FILE"}:
            raise ValueError("Existing Turnip rendering mode override")
        if key == b"TU_DEBUG" and set(value.split(b",")) - {b"NOCONFORM", b""}:
            raise ValueError("Conflicting Turnip debug configuration")


def require_alloc_stats(alloc_stats, wsi, pace, control=False, *, pace_2816=False, pace_tail=False):
    if pace_tail and (pace_2816 or not alloc_stats):
        raise ValueError("--tail-pace requires --alloc-stats and conflicts with --extend-pace")
    if pace_2816 and not alloc_stats:
        raise ValueError("--extend-pace requires --alloc-stats")
    if alloc_stats and (not wsi or not pace or control):
        raise ValueError("--alloc-stats requires --pace --wsi")


def require_scratch_stats(scratch_stats, alloc_stats, wsi, pace, *, control=False, pace_2816=False,
                          pace_tail=False, gpu_queue=False, blit_timing=False, four_images=False,
                          profiled=False, prefer_sysmem=False, sync_normal=False):
    if not scratch_stats:
        return
    for enabled, option in ((control, "--control"), (pace_2816, "--extend-pace"),
                            (pace_tail, "--tail-pace"), (gpu_queue, "--gpu-queue"),
                            (blit_timing, "--blit-timing"), (four_images, "--four-images"),
                            (profiled, "--turnip-profiled"), (prefer_sysmem, "--turnip-prefer-sysmem"),
                            (sync_normal, "--sync-normal")):
        if enabled:
            raise ValueError("--scratch-stats conflicts with " + option)
    if not (alloc_stats and wsi and pace):
        raise ValueError("--scratch-stats requires --alloc-stats --pace --wsi")


def require_scratch_experiment(cmdpool_trim, texture_shadow, scratch_stats, *, fex_lifetime=None,
                               fex_collect=None, helper_mib=None, cache_stats=False, link_stats=False,
                               l1_layout=False, memory_trace=False, conversion_trace=False, heap_sample=False,
                               tray_clock=False):
    if cmdpool_trim is None and not texture_shadow:
        return
    if cmdpool_trim not in (None, "control", "trim"):
        raise ValueError("Unsupported command pool trim mode")
    if texture_shadow and cmdpool_trim is not None:
        raise ValueError("--texture-shadow conflicts with --cmdpool-trim")
    experiment = "--texture-shadow" if texture_shadow else "--cmdpool-trim"
    if not scratch_stats:
        raise ValueError(experiment + " requires --scratch-stats --alloc-stats --pace --wsi")
    for active, option in ((fex_collect is not None, "--fex-collect"), (helper_mib is not None, "--helper-mib"),
                           (cache_stats, "--cache-stats"), (link_stats, "--link-stats"), (l1_layout, "--l1-layout"),
                           (memory_trace, "--memory-trace"), (conversion_trace, "--conversion-trace"),
                           (heap_sample, "--heap-sample"), (tray_clock, "--tray-clock")):
        if active:
            raise ValueError(experiment + " conflicts with " + option)
    if texture_shadow and fex_lifetime is False:
        raise ValueError("--texture-shadow requires --fex-lifetime")


def require_prefer_sysmem(prefer_sysmem, *, profiled, gpu_queue, alloc_stats):
    if prefer_sysmem:
        for enabled, option in ((profiled, "--turnip-profiled"), (gpu_queue, "--gpu-queue"),
                                (alloc_stats, "--alloc-stats")):
            if enabled:
                raise ValueError("--turnip-prefer-sysmem conflicts with " + option)


def require_gpu_queue(gpu_queue, wsi, pace, *, alloc_stats=False, blit_timing=False,
                      four_images=False, profiled=False, control=False):
    if not gpu_queue:
        return
    for enabled, option in ((alloc_stats, "--alloc-stats"), (blit_timing, "--blit-timing"),
                            (four_images, "--four-images"), (profiled, "--turnip-profiled"), (control, "--control")):
        if enabled:
            raise ValueError("--gpu-queue conflicts with " + option)
    if not (wsi and pace):
        raise ValueError("--gpu-queue requires --pace --wsi")


def shortcut(original, *, wsi=False, pace=False, alloc_stats=False, gpu_queue=False, memory_trace=False, four_images=False,
             blit_timing=False, profiled=False, prefer_sysmem=False, cache_stats=False, link_stats=False,
             fex_collect=None, scratch_stats=False, cmdpool_trim=None, texture_shadow=False, boot_30hz=False,
             profile_stats=False, private_exec=False, tso_relaxed=False, oryon_10x=False, jsc_baseline=False):
    require_scratch_experiment(cmdpool_trim, texture_shadow, scratch_stats, fex_collect=fex_collect,
                               cache_stats=cache_stats, link_stats=link_stats, memory_trace=memory_trace)
    require_scratch_stats(scratch_stats, alloc_stats, wsi, pace, gpu_queue=gpu_queue, blit_timing=blit_timing,
                          four_images=four_images, profiled=profiled, prefer_sysmem=prefer_sysmem)
    if private_exec and not profile_stats:
        raise ValueError("Private execution cache requires profiling")
    if jsc_baseline and not (private_exec or oryon_10x):
        raise ValueError("--jsc-baseline requires --fex-private-exec or --fex-oryon-10x")
    if (profile_stats or oryon_10x) and (fex_collect is not None or cache_stats or link_stats):
        raise ValueError("Select one FEX build")
    if fex_collect is not None and (fex_collect not in ("control", "exit") or cache_stats or link_stats or oryon_10x):
        raise ValueError("Select one FEX build and a supported collection mode")
    require_prefer_sysmem(prefer_sysmem, profiled=profiled, gpu_queue=gpu_queue, alloc_stats=alloc_stats)
    require_gpu_queue(gpu_queue, wsi, pace, alloc_stats=alloc_stats, blit_timing=blit_timing,
                      four_images=four_images, profiled=profiled)
    require_alloc_stats(alloc_stats, wsi, pace)
    rows = original.splitlines()
    required = {b"screenSize=1280x720", b"stratosWindow=1", b"mapMergeShim=1", b"container_id=4"}
    for item in required:
        prefix = item.split(b"=", 1)[0] + b"="
        if [x for x in rows if x.lstrip().startswith(prefix)] != [item]:
            raise ValueError("Missing or conflicting window setting")
    if b"StratosUITest.exe" not in original:
        raise ValueError("Expected isolated 2D window")
    env_rows = [x for x in rows if x.lstrip().startswith(b"envVars=")]
    if len(env_rows) != 1 or not env_rows[0].startswith(b"envVars="):
        raise ValueError("Expected a single shortcut environment")
    env = env_rows[0]
    fields = env[8:].split()
    keys = environment_keys(fields)
    if FEX_COLLECT_ENV in keys:
        raise ValueError("Existing FEX collection override")
    if (b"DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120" not in fields
            or b"FEX_APP_CONFIG=C:/stratos-xr/fex-view.json" not in fields
            or b"libstratos_pages.so" not in env or b"libmap_merge_shim.so" not in env
            or keys.intersection({b"STRATOS_FEX_CACHE_STATS", b"STRATOS_FEX_LINK_STATS"}) or any(k.startswith(b"VKD3D_WINDOW_") for k in keys)):
        raise ValueError("Unexpected benchmark environment")
    trace = b" VKD3D_WINDOW_WSI=1" if wsi else b""
    if pace:
        trace += b" VKD3D_WINDOW_PACE=1"
    if boot_30hz:
        if not (wsi and pace):
            raise ValueError("Boot rate experiment needs paced WSI")
        trace += b" VKD3D_FRAME_RATE=30"
    if alloc_stats:
        trace += b" " + ALLOC_STATS_MARKER + b"=1"
    if cmdpool_trim is not None:
        trace += b" " + CMDPOOL_TRIM_ENV + (b"=1" if cmdpool_trim == "trim" else b"=0")
    if texture_shadow:
        trace += b" " + TEXTURE_SHADOW_ENV + b"=1"
    if gpu_queue:
        if b"TU_AUTOTUNE_ALGO" in keys:
            raise ValueError("Existing Turnip algorithm override")
        trace += b" " + GPU_QUEUE_MARKER + b"=1"
    if cache_stats or link_stats:
        trace += b" STRATOS_FEX_CACHE_STATS=1"
    if link_stats:
        trace += b" STRATOS_FEX_LINK_STATS=1"
    if profile_stats or oryon_10x:
        trace += b" " + PROFILE_ENV + b"=1"
    if private_exec or oryon_10x:
        trace += b" " + EXEC_ENV + b"=1"
    tso_keys = {b"FEX_TSOENABLED", b"FEX_VECTORTSOENABLED", b"FEX_MEMCPYSETTSOENABLED",
                b"FEX_HALFBARRIERTSOENABLED", b"FEX_VOLATILEMETADATA"}
    if tso_relaxed:
        trace += (b" FEX_TSOENABLED=0 FEX_VECTORTSOENABLED=0 FEX_MEMCPYSETTSOENABLED=0"
                  b" FEX_HALFBARRIERTSOENABLED=0 FEX_VOLATILEMETADATA=1")
    if jsc_baseline:
        trace += (b" JSC_useLLInt=true JSC_useJIT=true JSC_useDFGJIT=false JSC_useFTLJIT=false"
                  b" JSC_useRegExpJIT=false JSC_useConcurrentJIT=false JSC_useConcurrentGC=false")
    if fex_collect is not None:
        trace += b" " + FEX_COLLECT_ENV + (b"=1" if fex_collect == "exit" else b"=0")
    if four_images:
        trace += b" " + SWAPCHAIN_IMAGES + b"=4"
    if profiled or prefer_sysmem:
        check_turnip_options(fields, prefer_sysmem=prefer_sysmem)
        trace += b" TU_AUTOTUNE_ALGO=" + (b"prefer_sysmem" if prefer_sysmem else b"profiled")
    if blit_timing:
        if not wsi:
            raise ValueError("Blit timestamps require WSI request tracking")
        trace += b" VKD3D_WINDOW_BLIT_TIMING=1"
    launch_fields = fields
    if tso_relaxed:
        launch_fields = [f for f in launch_fields if f.partition(b"=")[0].upper() not in tso_keys]
    if jsc_baseline:
        launch_fields = [f for f in launch_fields if not f.partition(b"=")[0].upper().startswith(b"JSC_")]
    launch_env = b"envVars=" + b" ".join(launch_fields)
    expected = b"VKD3D_CONFIG=no_upload_hvv"
    if memory_trace or blit_timing:
        if (expected not in fields or b"VKD3D_DEBUG=info" not in fields or
                rb"VKD3D_LOG_FILE=C:\stratos-xr\msfs-vkd3d.log" not in fields):
            raise ValueError("Expected the existing private vkd3d budget and log settings")
    if memory_trace:
        launch_env = re.sub(rb"(?<!\S)" + expected + rb"(?=\s|$)",
                            expected + b",log_memory_budget", launch_env[8:])
        launch_env = b"envVars=" + launch_env
    updates = {b"screenSize=1280x720": b"screenSize=1920x1080",
               env: launch_env + b" VKD3D_WINDOW_PRESENT=1" + trace}
    return b"".join(updates.get(line, line) + raw[len(line):]
                    for raw, line in zip(original.splitlines(keepends=True), rows))


def normal_sync(desktop, driver_config):
    """Only affect this launch. Keep the current driver, memory and extension choices."""
    sections = desktop.splitlines()
    if (sections.count(b"[Extra Data]") != 1
            or any(line.startswith((b"graphicsDriverConfig=", b"frameSync=")) for line in sections)
            or b"WRAPPER_DISABLE_PRESENT_WAIT=" in desktop):
        raise ValueError("Unexpected frame sync override")
    if not re.fullmatch(rb"[A-Za-z0-9_]+=[A-Za-z0-9_.,-]*(;[A-Za-z0-9_]+=[A-Za-z0-9_.,-]*)*", driver_config):
        raise ValueError("Invalid graphics configuration")
    fields = driver_config.split(b";")
    keys = [field.partition(b"=")[0] for field in fields]
    if (len(set(keys)) != len(keys) or b"frameSync=Never" not in fields
            or b"adrenotoolsTurnip=1" not in fields or b"version" not in keys):
        raise ValueError("Expected the existing Turnip profile with frameSync=Never")
    fields[fields.index(b"frameSync=Never")] = b"frameSync=Normal"
    result = []
    for line in desktop.splitlines(keepends=True):
        result.append(line)
        if line.rstrip(b"\r\n") == b"[Extra Data]":
            eol = line[len(b"[Extra Data]"):]
            if not eol:
                raise ValueError("Missing shortcut options")
            result.append(b"graphicsDriverConfig=" + b";".join(fields) + eol)
    return b"".join(result)


def alternate(name, *, diagnostic=False, pace=False, alloc_stats=False, scratch_stats=False,
              gpu_queue=False, pace_2816=False, pace_tail=False, cmdpool_trim=None, texture_shadow=False):
    require_scratch_experiment(cmdpool_trim, texture_shadow, scratch_stats)
    require_scratch_stats(scratch_stats, alloc_stats, diagnostic, pace, gpu_queue=gpu_queue,
                          pace_2816=pace_2816, pace_tail=pace_tail)
    require_gpu_queue(gpu_queue, diagnostic, pace, alloc_stats=alloc_stats)
    require_alloc_stats(alloc_stats, diagnostic, pace, pace_2816=pace_2816, pace_tail=pace_tail)
    directory, original = LIBS[name]
    data = (ROOT / "build" / directory / name).read_bytes()
    digest = sha(data)
    if not data.startswith(b"MZ") or digest == original:
        raise ValueError("Missing alternate " + name)
    accepted = {original, digest}
    if name == "mfmediaengine.dll":
        # This PE-only DLL needs no Wine Unix dispatcher. A builtin signature
        # would redirect Wine to the shared Proton copy instead of system32.
        if (data[64:81] != b"Wine builtin DLL\0" or b"Queued session shutdown" not in data
                or b"__wine_unix_call_dispatcher" in data):
            raise ValueError("Expected the PE-only media shutdown build")
        data = data[:64] + b"Stratos local PE\0" + data[81:]
        accepted.update((PREVIOUS_MEDIA, sha(data)))
    elif (name != "d3d12core.dll" or b"VKD3D_WINDOW_PRESENT" not in data or
          any(marker in data for marker in (b"VKD3D_WINDOW_PACE", b"VKD3D_WINDOW_WSI", ALLOC_STATS_MARKER,
                                            SCRATCH_STATS_MARKER, GPU_QUEUE_MARKER, CMDPOOL_TRIM_ENV,
                                            TEXTURE_SHADOW_ENV))):
        raise ValueError("Missing alternate " + name)
    else:
        # Keep the stock and measured baseline DLLs recoverable even when
        # the diagnostic build directory has been removed.
        accepted.update((WSI_SHA256, PACE_SHA256, PACE_WSI_SHA256, ALLOC_STATS_SHA256, SCRATCH_STATS_SHA256,
                         GPU_QUEUE_SHA256, PACE_2816_SHA256, PACE_TAIL_SHA256, CMDPOOL_TRIM_SHA256,
                         TEXTURE_SHADOW_SHA256))
        if pace or diagnostic:
            if cmdpool_trim is not None:
                folder, expected = "window-cmdpool-trim", CMDPOOL_TRIM_SHA256
            elif texture_shadow:
                folder, expected = "window-texture-shadow", TEXTURE_SHADOW_SHA256
            elif scratch_stats:
                folder, expected = "window-scratch-stats", SCRATCH_STATS_SHA256
            elif gpu_queue:
                folder, expected = "window-gpu-queue", GPU_QUEUE_SHA256
            elif pace_tail:
                folder, expected = "window-pace-tail", PACE_TAIL_SHA256
            elif pace_2816:
                folder, expected = "window-pace-2816", PACE_2816_SHA256
            elif alloc_stats:
                folder, expected = "window-alloc-stats", ALLOC_STATS_SHA256
            else:
                folder, expected = {
                    (True, True): ("window-paced-wsi", PACE_WSI_SHA256),
                    (True, False): ("window-paced", PACE_SHA256),
                    (False, True): ("window-wsi-diagnostic", WSI_SHA256),
                }[pace, diagnostic]
            data = (ROOT / "build" / folder / name).read_bytes()
            marker_end = b"\0" if gpu_queue or scratch_stats else b""
            queue_marker = GPU_QUEUE_MARKER + marker_end
            alloc_marker = ALLOC_STATS_MARKER + b"\0" if alloc_stats else ALLOC_STATS_MARKER
            if (sha(data) != expected or not data.startswith(b"MZ") or b"VKD3D_WINDOW_PRESENT" + marker_end not in data or
                    (b"VKD3D_WINDOW_PACE" + marker_end in data) != pace or
                    (b"VKD3D_WINDOW_WSI" + marker_end in data) != diagnostic or
                    (alloc_marker in data) != alloc_stats or (queue_marker in data) != gpu_queue or
                    (SCRATCH_STATS_MARKER in data) != scratch_stats or
                    (CMDPOOL_TRIM_ENV + b"\0" in data) != (cmdpool_trim is not None) or
                    (TEXTURE_SHADOW_ENV + b"\0" in data) != texture_shadow):
                raise ValueError("Unrecognized diagnostic build for " + folder)
    return data, "|".join(sorted(accepted))


def fex_mode(lifetime, helper_mib, cache_stats=False, link_stats=False, l1_layout=False, fex_collect=None, *, core_lto=False, profile_stats=False, profile_causes=False, private_exec=False, oryon_10x=False):
    if fex_collect not in (None, "control", "exit"):
        raise ValueError("Unsupported FEX collection mode")
    variants = [(oryon_10x, "oryon-10x"), (private_exec, "private-exec"), (profile_causes, "profile-causes"), (profile_stats, "profile-stats"), (core_lto, "core-lto"), (lifetime, "lifetime"), (cache_stats, "cache-stats"), (link_stats, "link-stats"),
                (l1_layout, "l1-layout"), (helper_mib is not None, "helper"), (fex_collect is not None, "collect")]
    selected = [mode for enabled, mode in variants if enabled]
    if len(selected) > 1 or (helper_mib is not None and (type(helper_mib) is not int or helper_mib not in (32, 64))):
        raise ValueError("Select one FEX build and a supported helper size")
    return selected[0] if selected else "view"


def install(*, wsi=False, pace=False, control=False, alloc_stats=False, scratch_stats=False,
            gpu_queue=False, fex_lifetime=False, core_lto=False, profile_stats=False, profile_causes=False, private_exec=False, oryon_10x=False, helper_mib=None,
            cache_stats=False, link_stats=False, l1_layout=False, pace_2816=False, pace_tail=False, fex_collect=None,
            cmdpool_trim=None, texture_shadow=False):
    require_scratch_experiment(cmdpool_trim, texture_shadow, scratch_stats, fex_lifetime=fex_lifetime,
                               fex_collect=fex_collect, helper_mib=helper_mib, cache_stats=cache_stats,
                               link_stats=link_stats, l1_layout=l1_layout)
    require_scratch_stats(scratch_stats, alloc_stats, wsi, pace, control=control, gpu_queue=gpu_queue,
                          pace_2816=pace_2816, pace_tail=pace_tail)
    require_gpu_queue(gpu_queue, wsi, pace, alloc_stats=alloc_stats, control=control)
    require_alloc_stats(alloc_stats, wsi, pace, control, pace_2816=pace_2816, pace_tail=pace_tail)
    mode = fex_mode(fex_lifetime, helper_mib, cache_stats, link_stats, l1_layout, fex_collect,
                    core_lto=core_lto, profile_stats=profile_stats, profile_causes=profile_causes, private_exec=private_exec,
                    oryon_10x=oryon_10x)
    check_build(mode)
    profile_stats = mode in ("profile-stats", "profile-causes", "private-exec", "oryon-10x")
    files = {name: alternate(name, diagnostic=wsi or control, pace=pace, alloc_stats=alloc_stats, scratch_stats=scratch_stats,
                             gpu_queue=gpu_queue, pace_2816=pace_2816, pace_tail=pace_tail, cmdpool_trim=cmdpool_trim,
                             texture_shadow=texture_shadow)
             for name in LIBS}
    source = private("cat " + DESKTOP + "StratosView.desktop")
    desktop = shortcut(source)
    if gpu_queue:
        # Validate the one-run GPU profile before staging the ordinary shortcut.
        shortcut(source, wsi=wsi, pace=pace, gpu_queue=True)
    if alloc_stats or gpu_queue or profile_stats or fex_collect is not None:
        check_container_overrides(gpu_queue=gpu_queue)
    original = private(f'test ! -L "{CFG}"; cat "{CFG}"')
    new = profile(original)
    private(f'test ! -L {SAVE}; mkdir -p {SAVE}')
    # Check all originals first. Independently staged files make a partial install resumable.
    private(LOCAL_PREFIX + "".join(f"""
t={SYSTEM32}/{name}
b={SAVE}/{name}.original
test -f "$t" && test ! -L "$t" && test ! -L "$b" || exit 1
current=$(sha256sum "$t" | cut -d' ' -f1)
case "$current" in
    {accepted}) ;;
    *) exit 1 ;;
esac
if test -e "$b" || test "$current" != {LIBS[name][1]}; then
    test "$(sha256sum "$b" | cut -d' ' -f1)" = {LIBS[name][1]}
fi
""" for name, (_, accepted) in files.items()))
    for name, (data, _) in files.items():
        stage(f"{SAVE}/{name}.{sha(data)}", data)
    stage(ENTRY, desktop)
    private(f"""
cd {SAVE}
test ! -L original.opt
if test ! -e original.opt; then cp -p "$OLDPWD/{CFG}" original.opt; fi
test -s original.opt
""")
    for name, (data, accepted) in files.items():
        private(LOCAL_PREFIX + f"""
t={SYSTEM32}/{name}
b={SAVE}/{name}.original
test ! -L "$b"
if test ! -e "$b"; then cp -p "$t" "$b"; fi
test "$(sha256sum "$b" | cut -d' ' -f1)" = {LIBS[name][1]}
test ! -L "$t"
case "$(sha256sum "$t" | cut -d' ' -f1)" in
    {sha(data)}) exit 0 ;;
    {accepted}) ;;
    *) exit 1 ;;
esac
tmp=$(mktemp "$t.XXXXXX")
cp {SAVE}/{name}.{sha(data)} "$tmp"
chmod 700 "$tmp"
test "$(sha256sum "$tmp" | cut -d' ' -f1)" = {sha(data)}
mv -f "$tmp" "$t"
""")
    private(f"""
cfg="{CFG}"
tmp=$(mktemp "$cfg.XXXXXX")
cat >"$tmp"
test "$(sha256sum "$tmp" | cut -d' ' -f1)" = {sha(new)}
test "$(sha256sum "$cfg" | cut -d' ' -f1)" = {sha(original)}
mv -f "$tmp" "$cfg"
""", new)
    print("Prepared Stratos1080, 1920x1080 TAA 100%, fixed quality, no frame generation")


def start_shortcut(path, name):
    subprocess.run(["adb", "shell", "am", "start", "-W", "-n", WINDOW, "--ei", "container_id", "4",
                    "--es", "shortcut_path", path, "--es", "shortcut_name", name], check=True)


def probe():
    name = "StratosMediaProbe"
    exe, entry = name + ".exe", DESKTOP + name + ".desktop"
    private(LOCAL_PREFIX)
    stage(BASE + "/" + exe, (ROOT / "build" / exe).read_bytes())
    stage(entry, probe_shortcut(4, True, host=exe, extra_env={"WINEDEBUG": "-all"}))
    report = BASE + "/media-probe.txt"
    directory = private(f"test ! -L {report}; : >{report}; pwd").decode().strip()
    start_shortcut(directory + "/" + entry, name)
    # private() requires an idle server. The probe keeps Wine running for 3s.
    for _ in range(20):
        time.sleep(1)
        result = subprocess.check_output(["adb", "shell", "-T", "run-as", APP, "cat", report])
        if result:
            if result.strip() != b"result=pass":
                raise ValueError("Media probe failed: " + result[:120].decode("ascii", "replace").strip())
            print("result=pass")
            return
    raise ValueError("Media probe timed out")


def tray_launcher(instance, *, clock=False):
    """Change only this run's executable and its window class reference."""
    old = b"StratosUITest.exe"
    rows = instance.splitlines()
    exec_rows = [line for line in rows if line.startswith(b"Exec=")]
    classes = [line for line in rows if line.startswith(b"StartupWMClass=")]
    if (len(exec_rows) != 1 or exec_rows[0].count(old) != 1 or len(classes) > 1
            or (classes and classes[0] != b"StartupWMClass=" + old)
            or instance.count(old) != 1 + len(classes)):
        raise ValueError("Expected a single test launcher in Exec")
    name = "ClockStratosTray.exe" if clock else "StratosTray.exe"
    data = (ROOT / "build/window-tray" / name).read_bytes()
    if sha(data) != (CLOCK_TRAY_SHA256 if clock else TRAY_SHA256):
        raise ValueError("Unexpected tray launcher")
    stage(BASE + "/" + name, data)
    return instance.replace(old, name.encode("ascii"))


def check_container_overrides(*, profiled=False, prefer_sysmem=False, gpu_queue=False):
    def unique_fields(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("Duplicate container setting")
        return data

    path = f"{HOME}/.container"
    raw = private(f'test -f "{path}" && test ! -L "{path}" && cat "{path}"')
    config = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(config, dict) or config.get("id") != 4 or not isinstance(config.get("envVars"), str):
        raise ValueError("Expected the isolated container environment")
    fields = config["envVars"].encode().split()
    keys = environment_keys(fields)
    if FEX_COLLECT_ENV in keys:
        raise ValueError("Existing container FEX collection override")
    if keys.intersection({b"STRATOS_FEX_CACHE_STATS", b"STRATOS_FEX_LINK_STATS"}) or any(key.startswith(b"VKD3D_WINDOW_") for key in keys):
        raise ValueError("Existing container diagnostic override")
    if gpu_queue and b"TU_AUTOTUNE_ALGO" in keys:
        raise ValueError("Existing Turnip algorithm override")
    if profiled or prefer_sysmem:
        check_turnip_options(fields, prefer_sysmem=prefer_sysmem)
        driver = config.get("graphicsDriverConfig")
        if not isinstance(driver, str) or driver.split(";").count("adrenotoolsTurnip=1") != 1:
            raise ValueError("Expected the Turnip graphics driver")


def archive_cache_stats():
    """Only move a recognized 4 KiB v1 stats page while the prefix is idle."""
    if __package__:
        from .window_cache_stats import decode_page
    else:
        from window_cache_stats import decode_page
    path = BASE + "/window-cache-stats-v1.bin"
    data = private(f"""
test ! -L {path} || exit 1
if test -e {path}; then
    test -f {path} && test "$(stat -c %s {path})" = 4096 || exit 1
    cat {path}
fi
""")
    if not data:
        return
    decode_page(data)
    private(f"""
test -d {SAVE} && test ! -L {SAVE} && test ! -L {path} || exit 1
test "$(sha256sum {path} | cut -d' ' -f1)" = {sha(data)}
dest=$(mktemp -d {SAVE}/cache-stats.XXXXXX)
mv {path} "$dest/"
""")


def stage_library(path, data):
    """Atomically (re)place a private native library and verify its SHA-256 on the device."""
    private(f"""
test ! -L {path}
tmp=$(mktemp {BASE}/stage.XXXXXX)
cat >"$tmp"
test "$(sha256sum "$tmp" | cut -d' ' -f1)" = {sha(data)}
chmod 700 "$tmp"
mv -f "$tmp" {path}
test -f {path} && test ! -L {path} && test "$(sha256sum {path} | cut -d' ' -f1)" = {sha(data)}
""", data)


def remote_library(name, data):
    """Stage a native library under C:\\stratos-xr and return its absolute app-private path."""
    rel = f"{BASE}/{name}"
    stage_library(rel, data)
    app = private(f"test ! -L {rel} && test -f {rel} && test \"$(sha256sum {rel} | cut -c1-64)\" = {sha(data)} && pwd").decode().strip()
    if not app.startswith("/") or any(c.isspace() for c in app):
        raise ValueError("Unexpected application directory")
    return f"{app}/{rel}"


def ahb_activate(entry, remote_path):
    """Append the Turnip AHB enabler to LD_PRELOAD and set STRATOS_XR_AHB=1 for this launch."""
    if not remote_path.startswith("/") or any(c.isspace() for c in remote_path):
        raise ValueError("Invalid remote library path")
    rows = [row for row in entry.splitlines() if row.lstrip().startswith(b"envVars=")]
    if len(rows) != 1 or not rows[0].startswith(b"envVars=") or b"STRATOS_XR_AHB" in entry:
        raise ValueError("Unexpected or conflicting Turnip AHB shortcut")
    parts, preload = [], False
    for part in rows[0][len(b"envVars="):].split():
        if part.startswith(b"LD_PRELOAD="):
            preload = True
            if remote_path.encode() not in part[len(b"LD_PRELOAD="):].split(b":"):
                part += b":" + remote_path.encode()
        parts.append(part)
    if not preload:
        parts.append(b"LD_PRELOAD=" + remote_path.encode())
    parts.append(b"STRATOS_XR_AHB=1")
    return entry.replace(rows[0], b"envVars=" + b" ".join(parts), 1)


def launch(*, wsi=False, pace=False, control=False, alloc_stats=False, scratch_stats=False,
           gpu_queue=False, sync_normal=False, conversion_trace=False, mf_pool=False,
           conversion_meta=False, heap_sample=False, memory_trace=False, gpu_color=False, fex_lifetime=False, core_lto=False, profile_stats=False, profile_causes=False, private_exec=False, oryon_10x=False, tso_relaxed=False, jsc_baseline=False, vfs_cache=False, boot_video_freeze=False, stratos_ahb=False, steam_tray=False, boot_30hz=False,
           helper_mib=None, four_images=False, blit_timing=False, profiled=False, cache_stats=False, link_stats=False,
           l1_layout=False, tray_clock=False, prefer_sysmem=False, pace_2816=False, pace_tail=False, fex_collect=None,
           cmdpool_trim=None, texture_shadow=False):
    require_scratch_experiment(cmdpool_trim, texture_shadow, scratch_stats, fex_lifetime=fex_lifetime,
                               fex_collect=fex_collect, helper_mib=helper_mib, cache_stats=cache_stats,
                               link_stats=link_stats, l1_layout=l1_layout, memory_trace=memory_trace,
                               conversion_trace=conversion_trace, heap_sample=heap_sample, tray_clock=tray_clock)
    if boot_video_freeze and mf_pool:
        raise ValueError("--boot-video-freeze conflicts with --mf-pool")
    if jsc_baseline and not (private_exec or oryon_10x):
        raise ValueError("--jsc-baseline requires --fex-private-exec or --fex-oryon-10x")
    if mf_pool and not (gpu_color and conversion_meta and steam_tray):
        raise ValueError("The media pool trial requires hardware color conversion, metadata and the tray")
    if boot_30hz and (not (wsi and pace and conversion_meta and gpu_color) or four_images or sync_normal):
        raise ValueError("Boot rate experiment requires --pace --wsi --conversion-meta --gpu-color and normal image count")
    if heap_sample and (not conversion_meta or not gpu_color or conversion_trace):
        raise ValueError("Heap samples require --conversion-meta and --gpu-color")
    require_scratch_stats(scratch_stats, alloc_stats, wsi, pace, control=control, gpu_queue=gpu_queue,
                          pace_2816=pace_2816, pace_tail=pace_tail, blit_timing=blit_timing, four_images=four_images,
                          profiled=profiled, prefer_sysmem=prefer_sysmem, sync_normal=sync_normal)
    require_prefer_sysmem(prefer_sysmem, profiled=profiled, gpu_queue=gpu_queue, alloc_stats=alloc_stats)
    if tray_clock and not (steam_tray and alloc_stats):
        raise ValueError("Clock samples require the allocation diagnostic and tray launcher")
    require_gpu_queue(gpu_queue, wsi, pace, alloc_stats=alloc_stats, blit_timing=blit_timing,
                      four_images=four_images, profiled=profiled, control=control)
    require_alloc_stats(alloc_stats, wsi, pace, control, pace_2816=pace_2816, pace_tail=pace_tail)
    if __package__:
        from .window_hwvideo import prepare
    else:
        from window_hwvideo import prepare
    mode = fex_mode(fex_lifetime, helper_mib, cache_stats, link_stats, l1_layout, fex_collect,
                    core_lto=core_lto, profile_stats=profile_stats, profile_causes=profile_causes, private_exec=private_exec,
                    oryon_10x=oryon_10x)
    check_build(mode)
    profile_stats = mode in ("profile-stats", "profile-causes", "private-exec", "oryon-10x")
    base = private(f"cat {ENTRY}")
    original = private("cat " + DESKTOP + "StratosView.desktop")
    if base != shortcut(original):
        raise ValueError("Benchmark shortcut changed")
    if any((boot_30hz, alloc_stats, gpu_queue, four_images, blit_timing, profiled, prefer_sysmem, cache_stats, link_stats,
            profile_stats, fex_collect is not None)):
        check_container_overrides(profiled=profiled, prefer_sysmem=prefer_sysmem, gpu_queue=gpu_queue)
    if profile_stats:
        require_new_profile()
    raw = private(f'cat "{CFG}"')
    if profile(raw) != raw:
        raise ValueError("Restore native resolution before starting")
    for name in LIBS:
        expected = sha(alternate(name, diagnostic=wsi or control, pace=pace, alloc_stats=alloc_stats,
                                 scratch_stats=scratch_stats, gpu_queue=gpu_queue,
                                 pace_2816=pace_2816, pace_tail=pace_tail, cmdpool_trim=cmdpool_trim,
                                 texture_shadow=texture_shadow)[0])
        target = f"{SYSTEM32}/{name}"
        private(LOCAL_PREFIX + f'test ! -L {target}; test "$(sha256sum {target} | cut -d" " -f1)" = {expected}')
    # Measurement flags live only in this launch's private hardware profile.
    instance = shortcut(original, wsi=wsi, pace=pace, boot_30hz=boot_30hz, alloc_stats=alloc_stats, gpu_queue=gpu_queue, memory_trace=memory_trace,
                        four_images=four_images, blit_timing=blit_timing, profiled=profiled, prefer_sysmem=prefer_sysmem,
                        cache_stats=cache_stats, link_stats=link_stats, fex_collect=fex_collect, profile_stats=profile_stats, private_exec=private_exec,
                        tso_relaxed=tso_relaxed, oryon_10x=oryon_10x, jsc_baseline=jsc_baseline,
                        scratch_stats=scratch_stats, cmdpool_trim=cmdpool_trim, texture_shadow=texture_shadow)
    if helper_mib is not None:
        instance = helper_profile(instance, helper_mib)
    if cache_stats or link_stats:
        archive_cache_stats()
    if steam_tray:
        instance = tray_launcher(instance, clock=tray_clock)
    if mf_pool:
        if __package__:
            from .window_mf_pool import activate
        else:
            from window_mf_pool import activate
        instance = activate(instance)
    if boot_video_freeze:
        if __package__:
            from .window_mf_freeze import activate as activate_freeze
        else:
            from window_mf_freeze import activate as activate_freeze
        instance = activate_freeze(instance)
    if vfs_cache:
        if __package__:
            from . import window_vfs_cache as vfs_mod
        else:
            import window_vfs_cache as vfs_mod
        if not vfs_mod.SO.is_file():
            raise ValueError(f"Missing {vfs_mod.SO}; run python3 -B scripts/window_vfs_cache.py build first")
        instance = vfs_mod.activate(instance, remote_library("libstratos_vfs_cache.so", vfs_mod.SO.read_bytes()))
    if stratos_ahb:
        ahb_so = ROOT / "build/turnip-ahb/libstratos_turnip_ahb.so"
        if not ahb_so.is_file():
            raise ValueError(f"Missing {ahb_so}; run scripts/build-turnip-ahb-enabler.sh first")
        instance = ahb_activate(instance, remote_library("libstratos_turnip_ahb.so", ahb_so.read_bytes()))
    if sync_normal:
        field = private(f"""test ! -L {HOME}/.container
grep -oE '"graphicsDriverConfig" *: *"[^"]*"' {HOME}/.container""").strip()
        match = re.fullmatch(rb'"graphicsDriverConfig" *: *"([^"]*)"', field)
        if not match:
            raise ValueError("Missing or ambiguous container graphics configuration")
        instance = normal_sync(instance, match[1])
    video_options = {}
    if gpu_color:
        video_options["gpu_color"] = True
    if heap_sample:
        video_options["heap_sample"] = True
    if boot_video_freeze:
        video_options["boot_video_freeze"] = True
    entry, name = prepare(instance, conversion_trace=conversion_trace, conversion_meta=conversion_meta,
                          **video_options)
    directory = private(f"""
test -d {SAVE} && test ! -L {SAVE} || exit 1
for mark in finish ready; do
    f={BASE}/$mark
    if test -e "$f"; then
        test -f "$f" && test ! -L "$f" || exit 1
        mv "$f" "$(mktemp {SAVE}/$mark.XXXXXX)"
    fi
done
pwd
""").decode().strip()
    start_shortcut(directory + "/" + entry, name)


def restore():
    # Preserve the most recent game-written options outside the synced directory.
    script = LOCAL_PREFIX + f'test -d {SAVE} && test ! -L {SAVE} || exit 1\n'
    copies = []
    for name, (_, digest) in LIBS.items():
        _, accepted = alternate(name)
        t, b = f"{SYSTEM32}/{name}", f"{SAVE}/{name}.original"
        script += f"""
test ! -L {t} && test ! -L {b} || exit 1
test "$(sha256sum {b} | cut -d' ' -f1)" = {digest}
case "$(sha256sum {t} | cut -d' ' -f1)" in {accepted}) ;; *) exit 1 ;; esac
"""
        copies.append((t, b))
    script += f"""
test -s {SAVE}/original.opt && test ! -L {SAVE}/original.opt && test ! -L "{CFG}" || exit 1
backup=$(mktemp -d {SAVE}/before-restore.XXXXXX)
cp -p "{CFG}" "$backup/UserCfg.opt"
"""
    for t, b in copies + [(CFG, SAVE + "/original.opt")]:
        script += f'tmp=$(mktemp "{t}.XXXXXX")\ncp -p "{b}" "$tmp"\ncmp "{b}" "$tmp"\nmv -f "$tmp" "{t}"\n'
    script += f'if test -f {ENTRY}; then mv {ENTRY} "$backup/"; fi\n'
    script += f'mv {SAVE}/original.opt "$backup/"\n'
    private(script)
    print("Restored window libraries and options. FEX has its own restore command.")


if __name__ == "__main__":
    scratch_requested = any(arg.startswith("--sc") and "--scratch-stats".startswith(arg) for arg in sys.argv[1:])
    cmdpool_options = [arg.partition("=")[0] for arg in sys.argv[1:]
                       if arg.startswith("--cm") and "--cmdpool-trim".startswith(arg.partition("=")[0])]
    shadow_options = [arg for arg in sys.argv[1:] if arg.startswith("--te") and "--texture-shadow".startswith(arg)]
    parser = argparse.ArgumentParser(description=__doc__,
                                     allow_abbrev=not (scratch_requested or cmdpool_options or shadow_options))
    actions = {"install": install, "restore": restore, "launch": launch, "probe": probe}
    parser.add_argument("action", choices=actions)
    timing = parser.add_mutually_exclusive_group()
    timing.add_argument("--wsi", action="store_true", help="use the pinned WSI build and measure queue waits")
    parser.add_argument("--pace", action="store_true", help="pace a bounded startup burst of graphics allocations")
    parser.add_argument("--alloc-stats", action="store_true",
                        help="use the pinned allocation diagnostic with install or launch --pace --wsi")
    parser.add_argument("--scratch-stats", action="store_true",
                        help="measure idle scratch pools with install or launch --alloc-stats --pace --wsi")
    parser.add_argument("--cmdpool-trim", choices=("control", "trim"),
                        help="compare command pool retention with install or launch --scratch-stats --alloc-stats --pace --wsi")
    parser.add_argument("--texture-shadow", action="store_true",
                        help="record committed texture shadow size and recorded copies with the lifetime and scratch builds")
    pacing = parser.add_mutually_exclusive_group()
    pacing.add_argument("--tail-pace", dest="pace_tail", action="store_true",
                        help="use the 2816 MiB diagnostic with 32 MiB/s after 1536 MiB")
    pacing.add_argument("--extend-pace", dest="pace_2816", action="store_true",
                        help="extend the allocation diagnostic to 2816 MiB of billed requests")
    parser.add_argument("--gpu-queue", action="store_true",
                        help="use the pinned graphics queue diagnostic with install or launch --pace --wsi")
    parser.add_argument("--boot-30hz", action="store_true",
                        help="temporary 30 FPS limit for this entire boot diagnostic process, never use for FPS tests")
    fex_options = parser.add_mutually_exclusive_group()
    fex_options.add_argument("--helper-mib", type=int, choices=(32, 64),
                             help="require the helper FEX build and set the WebHelper JIT size target")
    fex_options.add_argument("--fex-oryon-10x", dest="oryon_10x", action="store_true",
                             help="require the oryon-10x FEX build and enable STRATOS_FEX_EXEC_PAGES=1")
    fex_options.add_argument("--fex-private-exec", dest="private_exec", action="store_true",
                             help="test private execution-page invalidation with extended aggregate counters")
    fex_options.add_argument("--fex-profile-causes", dest="profile_causes", action="store_true",
                             help="require the extended private FEX counters for this game launch")
    fex_options.add_argument("--fex-profile-stats", dest="profile_stats", action="store_true",
                             help="require the private FEX counter build and opt this game launch into profiling")
    fex_options.add_argument("--core-lto", action="store_true",
                             help="require the pinned ARM64EC FEXCore link-time optimization experiment")
    fex_options.add_argument("--fex-lifetime", action="store_true",
                             help="require the separately installed FEX pool lifetime candidate instead of view")
    fex_options.add_argument("--l1-layout", action="store_true",
                             help="require ARM64EC L1-only reservations for caches with L2 already disabled")
    fex_options.add_argument("--link-stats", action="store_true",
                             help="require the FEX link stats build and record aggregate PMR usage")
    fex_options.add_argument("--cache-stats", action="store_true",
                             help="require the FEX cache stats build and collect aggregate game counters")
    fex_options.add_argument("--fex-collect", choices=("control", "exit"),
                             help="use the same FEX allocator comparison build with collection off or on")
    timing.add_argument("--control", action="store_true", help="use the same WSI build without queue timing")
    parser.add_argument("--sync-normal", action="store_true",
                        help="launch once with the Winlator Normal frame sync policy")
    parser.add_argument("--mf-pool", action="store_true",
                        help="Use the verified private 4K Wine media pool for this launch")
    parser.add_argument("--tso-relaxed", action="store_true",
                        help="Disable FEX TSO barriers and enable VolatileMetadata=1 (Oryon Gen3)")
    parser.add_argument("--jsc-baseline", action="store_true",
                        help="Enable Coherent GT JSC Baseline JIT (DFG/FTL off); requires --fex-private-exec or --fex-oryon-10x")
    parser.add_argument("--stratos-ahb", action="store_true",
                        help="Stage and preload libstratos_turnip_ahb.so (STRATOS_XR_AHB=1) for this launch")
    parser.add_argument("--vfs-cache", action="store_true",
                        help="Preload libstratos_vfs_cache.so with STRATOS_VFS_CACHE=1 for read-only MSFS packages")
    parser.add_argument("--boot-video-freeze", action="store_true",
                        help="Freeze 4K loading video after frame #1 via stratosmffreeze (conflicts with --mf-pool)")
    parser.add_argument("--gpu-color", action="store_true",
                        help="use the verified Adreno raw color filter in a new private profile")
    parser.add_argument("--steam-tray", action="store_true",
                        help="start the existing signed-in Steam client with -silent for this launch")
    parser.add_argument("--tray-clock", action="store_true",
                        help="allow fresh QPC readings in the diagnostic Steam tray launcher")
    video = parser.add_mutually_exclusive_group()
    video.add_argument("--conversion-trace", action="store_true",
                       help="report the first two converters downstream of the hardware decoder")
    video.add_argument("--conversion-meta", action="store_true",
                       help="report negotiated converter metadata across GStreamer bins")
    parser.add_argument("--heap-sample", action="store_true",
                        help="record sparse Bionic heap samples during hardware playback")
    parser.add_argument("--memory-trace", action="store_true",
                        help="log Vulkan heap sizes in the existing private vkd3d log for this run")
    parser.add_argument("--four-images", action="store_true",
                        help="request four vkd3d swapchain images for this launch")
    parser.add_argument("--blit-timing", action="store_true",
                        help="sample GPU timestamps every 31 presents in the private WSI log")
    parser.add_argument("--turnip-profiled", action="store_true",
                        help="use the profiled Turnip autotune algorithm for this launch")
    parser.add_argument("--turnip-prefer-sysmem", action="store_true",
                        help="prefer system-memory rendering in Turnip autotune for this launch")
    args = parser.parse_args()
    if args.boot_30hz and (sys.argv[1:].count("--boot-30hz") != 1 or args.action != "launch"):
        parser.error("--boot-30hz requires its full option name once with launch")
    if args.boot_video_freeze and args.mf_pool:
        parser.error("--boot-video-freeze conflicts with --mf-pool")
    if args.jsc_baseline and not (args.private_exec or args.oryon_10x):
        parser.error("--jsc-baseline requires --fex-private-exec or --fex-oryon-10x")
    if args.mf_pool and (args.action != "launch" or sys.argv[1:].count("--mf-pool") != 1
                         or not (args.gpu_color and args.conversion_meta and args.steam_tray)):
        parser.error("--mf-pool requires launch --gpu-color --conversion-meta --steam-tray")
    if args.private_exec and (sys.argv[1:].count("--fex-private-exec") != 1 or args.action not in ("install", "launch")):
        parser.error("--fex-private-exec requires its full option name once with install or launch")
    if args.profile_causes and (sys.argv[1:].count("--fex-profile-causes") != 1 or args.action not in ("install", "launch")):
        parser.error("--fex-profile-causes requires its full option name once with install or launch")
    if args.profile_stats and (sys.argv[1:].count("--fex-profile-stats") != 1 or args.action not in ("install", "launch")):
        parser.error("--fex-profile-stats requires its full option name once with install or launch")
    if args.core_lto and (sys.argv[1:].count("--core-lto") != 1 or args.action not in ("install", "launch")):
        parser.error("--core-lto requires its full option name once with install or launch")
    if args.cmdpool_trim is not None or args.texture_shadow:
        option, occurrences = ("--texture-shadow", shadow_options) if args.texture_shadow else ("--cmdpool-trim", cmdpool_options)
        if occurrences != [option] or args.action not in ("install", "launch"):
            parser.error(option + " requires its full option name once with install or launch")
        try:
            require_scratch_experiment(args.cmdpool_trim, args.texture_shadow, args.scratch_stats,
                                       fex_lifetime=args.fex_lifetime, fex_collect=args.fex_collect,
                                       helper_mib=args.helper_mib, cache_stats=args.cache_stats, link_stats=args.link_stats,
                                       l1_layout=args.l1_layout, memory_trace=args.memory_trace,
                                       conversion_trace=args.conversion_trace, heap_sample=args.heap_sample, tray_clock=args.tray_clock)
        except ValueError as exc:
            parser.error(str(exc))
    if args.fex_collect is not None:
        flags = [arg.partition("=")[0] for arg in sys.argv[1:]
                 if arg.startswith("--") and "--fex-collect".startswith(arg.partition("=")[0])]
        if flags != ["--fex-collect"] or args.action not in ("install", "launch"):
            parser.error("--fex-collect requires its full option name once with install or launch")
    if args.heap_sample and (args.action != "launch" or not args.conversion_meta or not args.gpu_color or
                             "--heap-sample" not in sys.argv[1:]):
        parser.error("--heap-sample requires launch --conversion-meta --gpu-color")
    if args.scratch_stats:
        if args.action not in ("install", "launch"):
            parser.error("--scratch-stats only applies to install and launch")
        try:
            require_scratch_stats(True, args.alloc_stats, args.wsi, args.pace, control=args.control,
                                  pace_2816=args.pace_2816, pace_tail=args.pace_tail, gpu_queue=args.gpu_queue,
                                  blit_timing=args.blit_timing, four_images=args.four_images,
                                  profiled=args.turnip_profiled, prefer_sysmem=args.turnip_prefer_sysmem,
                                  sync_normal=args.sync_normal)
        except ValueError as exc:
            parser.error(str(exc))
    if args.turnip_prefer_sysmem:
        if args.action != "launch":
            parser.error("--turnip-prefer-sysmem only applies to launch")
        try:
            require_prefer_sysmem(True, profiled=args.turnip_profiled, gpu_queue=args.gpu_queue, alloc_stats=args.alloc_stats)
        except ValueError as exc:
            parser.error(str(exc))
    if args.gpu_queue:
        if args.action not in ("install", "launch"):
            parser.error("--gpu-queue only applies to install and launch")
        try:
            require_gpu_queue(True, args.wsi, args.pace, alloc_stats=args.alloc_stats, blit_timing=args.blit_timing,
                              four_images=args.four_images, profiled=args.turnip_profiled, control=args.control)
        except ValueError as exc:
            parser.error(str(exc))
        if not {"--gpu-queue", "--pace", "--wsi"}.issubset(sys.argv[1:]):
            parser.error("--gpu-queue requires the full option names --gpu-queue --pace --wsi")
    if args.pace_tail and not args.alloc_stats:
        parser.error("--tail-pace requires --alloc-stats --pace --wsi")
    if args.pace_2816 and not args.alloc_stats:
        parser.error("--extend-pace requires --alloc-stats --pace --wsi")
    if args.tray_clock and not (args.action == "launch" and args.steam_tray and args.alloc_stats):
        parser.error("--tray-clock requires launch --steam-tray --alloc-stats")
    if args.alloc_stats and (args.action not in ("install", "launch") or not (args.pace and args.wsi)):
        parser.error("--alloc-stats requires install or launch with --pace --wsi")
    if args.turnip_profiled and args.action != "launch":
        parser.error("--turnip-profiled only applies to launch")
    if args.blit_timing and (args.action != "launch" or not args.wsi):
        parser.error("--blit-timing requires launch --wsi")
    if args.four_images and args.action != "launch":
        parser.error("--four-images only applies to launch")
    if args.action != "launch" and any((args.stratos_ahb, args.vfs_cache, args.boot_video_freeze)):
        parser.error("--stratos-ahb, --vfs-cache and --boot-video-freeze only apply to launch")
    if args.action != "launch" and any((args.sync_normal, args.conversion_trace, args.conversion_meta,
                                        args.memory_trace, args.gpu_color, args.steam_tray)):
        parser.error("sync, conversion, tray and memory options only apply to launch")
    if (any((args.wsi, args.control, args.pace, args.fex_lifetime, args.helper_mib, args.cache_stats, args.link_stats,
             args.l1_layout))
            and args.action not in ("install", "launch")):
        parser.error("DLL options only apply to install and launch")
    try:
        if args.action == "launch":
            launch(wsi=args.wsi, pace=args.pace, control=args.control, alloc_stats=args.alloc_stats,
                   scratch_stats=args.scratch_stats, gpu_queue=args.gpu_queue,
                   sync_normal=args.sync_normal, pace_2816=args.pace_2816, pace_tail=args.pace_tail, mf_pool=args.mf_pool,
                   conversion_trace=args.conversion_trace, conversion_meta=args.conversion_meta, heap_sample=args.heap_sample,
                   memory_trace=args.memory_trace, gpu_color=args.gpu_color, fex_lifetime=args.fex_lifetime,
                   steam_tray=args.steam_tray, boot_30hz=args.boot_30hz, helper_mib=args.helper_mib, four_images=args.four_images,
                   blit_timing=args.blit_timing, profiled=args.turnip_profiled, prefer_sysmem=args.turnip_prefer_sysmem, cache_stats=args.cache_stats,
                   link_stats=args.link_stats, l1_layout=args.l1_layout, tray_clock=args.tray_clock,
                   fex_collect=args.fex_collect, core_lto=args.core_lto, profile_stats=args.profile_stats, profile_causes=args.profile_causes, private_exec=args.private_exec,
                   oryon_10x=args.oryon_10x, tso_relaxed=args.tso_relaxed, jsc_baseline=args.jsc_baseline,
                   vfs_cache=args.vfs_cache, boot_video_freeze=args.boot_video_freeze, stratos_ahb=args.stratos_ahb,
                   cmdpool_trim=args.cmdpool_trim, texture_shadow=args.texture_shadow)
        elif args.action == "install":
            install(wsi=args.wsi, pace=args.pace, control=args.control, alloc_stats=args.alloc_stats,
                    scratch_stats=args.scratch_stats, gpu_queue=args.gpu_queue,
                    fex_lifetime=args.fex_lifetime, helper_mib=args.helper_mib, cache_stats=args.cache_stats,
                    link_stats=args.link_stats, l1_layout=args.l1_layout, pace_2816=args.pace_2816, pace_tail=args.pace_tail,
                    fex_collect=args.fex_collect, core_lto=args.core_lto, profile_stats=args.profile_stats, profile_causes=args.profile_causes, private_exec=args.private_exec,
                    oryon_10x=args.oryon_10x,
                    cmdpool_trim=args.cmdpool_trim, texture_shadow=args.texture_shadow)
        else:
            actions[args.action]()
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        parser.exit(1, f"1080p profile error: {exc}\n")
