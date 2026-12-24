#!/usr/bin/env python3
"""Validate the direct D3D12 sample before a lightweight Steam run in xuser-4."""
import argparse
import hashlib
import json
import re
import shlex
from pathlib import Path
import subprocess
import time

if __package__:
    from . import direct_cores, direct_mf_pool, jit_origin_trial, jit_scope_trial, pico_boot, phase1, steam, vr, window_fex, fex_profile_device, window_hwvideo, window_mf_freeze, window_mf_pool
    from .window_codec_evidence import collect_codec_evidence
else:
    import direct_cores, direct_mf_pool, jit_origin_trial, jit_scope_trial, pico_boot, phase1, steam, vr, window_fex, fex_profile_device, window_hwvideo, window_mf_freeze, window_mf_pool
    from window_codec_evidence import collect_codec_evidence

TSO_MODES = ("strict", "no-vec-tso", "relaxed")
GAME_TSO_MODES = ("off", "half", "strict")
DXGI_LIMITS = (12, 15, 24, 30)


def environment(p, *, sr_mode="sgsr1", interp_mode="ptw-depth", spirv_cache=False,
                tso_mode="strict", jsc_baseline=False, jsc_regexp=False, uma_clamp=None, quiet_logs=False,
                sleep_mirror=False, triple_ring=False, dxgi_fps_limit=None):
    if tso_mode not in TSO_MODES:
        raise ValueError(f"Unsupported TSO mode: {tso_mode}")
    if uma_clamp is not None:
        dev_mib, shared_mib = int(uma_clamp[0]), int(uma_clamp[1])
        if not (1024 <= dev_mib <= 6144 and 1024 <= shared_mib <= 6144):
            raise ValueError("UMA clamp out of safe 16GB bounds")
    root = p.private("pwd") + "/files/imagefs"
    native = p.shell("pm path com.winlator.cmod").splitlines()[0].removeprefix("package:").rsplit("/", 1)[0] + "/lib/arm64"
    preload = [root + "/usr/lib/libandroid-sysvshm.so", root + "/usr/lib/libevshim.so",
               native + "/libmap_merge_shim.so", root + "/home/xuser-4/.wine/drive_c/stratos-xr/vr/libstratos_turnip_ahb.so"]
    for path in preload:
        p.private("test -s " + shlex.quote(path))
    env = vr.track2_env(sr_mode=sr_mode, interp_mode=interp_mode, remote_ahb_so=":".join(preload))
    disabled_ext = "VK_EXT_fragment_shader_interlock"
    if spirv_cache:
        disabled_ext += ",VK_EXT_shader_module_identifier"
    env.update(WINEDLLOVERRIDES="stratos_xr=b;wineopenxr=;openxr_loader,dxgi,d3d12,d3d12core,d3dcompiler_47=n,b",
               VKD3D_CONFIG="no_upload_hvv",
               VKD3D_DISABLE_EXTENSIONS=disabled_ext,
               VKD3D_FEATURE_LEVEL="12_1", VKD3D_SHADER_MODEL="6_7",
               VKD3D_LOG_FILE=r"C:\stratos-xr\vr\direct-vkd3d.log",
               FEX_TSOENABLED="0" if tso_mode == "relaxed" else "1",
               FEX_VECTORTSOENABLED="1" if tso_mode == "strict" else "0",
               FEX_MEMCPYSETTSOENABLED="1" if tso_mode == "strict" else "0",
               FEX_HALFBARRIERTSOENABLED="0")
    if tso_mode == "relaxed":
        env["FEX_VOLATILEMETADATA"] = "1"
    if spirv_cache:
        env["VKD3D_SHADER_CACHE_PATH"] = r"C:\stratos-xr\vkd3d-spirv"
    if uma_clamp is not None:
        env["DXVK_CONFIG"] = f"dxgi.maxDeviceMemory={int(uma_clamp[0])};dxgi.maxSharedMemory={int(uma_clamp[1])}"
    if jsc_baseline:
        env.update(JSC_useLLInt="true", JSC_useJIT="true",
                   JSC_useDFGJIT="false", JSC_useFTLJIT="false",
                   JSC_useRegExpJIT="true" if jsc_regexp else "false",
                   JSC_useConcurrentJIT="false", JSC_useConcurrentGC="false")
    if quiet_logs:
        env.update(VKD3D_DEBUG="err", DXVK_LOG_LEVEL="none", WINEDEBUG="-all")
    if sleep_mirror:
        env["STRATOS_XR_SLEEP_MIRROR"] = "1"
    if triple_ring:
        env["STRATOS_XR_TRIPLE_RING"] = "1"
    if dxgi_fps_limit is not None:
        if type(dxgi_fps_limit) is not int or dxgi_fps_limit not in DXGI_LIMITS:
            raise ValueError("Unsupported DXGI frame rate limit")
        env["VKD3D_FRAME_RATE"] = str(dxgi_fps_limit)
    return env


def stage(p):
    digests = vr.verify_track2_artifacts()
    vr.device('''
test -f "$vr/.stratos-test"
mkdir -p "$vr/aarch64-windows" "$vr/aarch64-unix" "$vr/direct"
cp "$vr/../MSFS2024/openxr_loader.dll" "$vr/direct/openxr_loader.dll"
rm -f "$vr/direct/registry-ready"
for f in hello.txt loader.txt stratos_xr.log direct-vkd3d.log .verified-stratos; do
    if test -f "$vr/$f"; then mv "$vr/$f" "$vr/$f.$(date +%s)"; fi
done
''')
    for name, rel in [("stratos_xr.dll", "aarch64-windows/"), ("stratos_xr.so", "aarch64-unix/"),
                      ("stratos_xr.json", ""), ("libstratos_turnip_ahb.so", ""),
                      ("d3d12core.dll", "direct/"), ("hello_xr.exe", "direct/")]:
        path = vr.TRACK2_ARTIFACTS.get(name, vr.OUT / name)
        data = path.read_bytes()
        dest = f"{p.base}/vr/{rel}{name}"
        p.put(dest, data)
        if p.private("sha256sum " + dest).split()[0] != digests.get(name, hashlib.sha256(data).hexdigest()):
            raise ValueError("Staging failed for " + name)
    vr.device(r'''
owned() {
    test ! -L "$1"
    test ! -e "$1" || test -f "$vr/.stratos-xr-had-builtin-$2" || cmp "$1" "$3"
}
owned "$proton/lib/wine/aarch64-windows/stratos_xr.dll" pe-proton "$vr/aarch64-windows/stratos_xr.dll"
owned .wine/drive_c/windows/system32/stratos_xr.dll pe-system32 "$vr/aarch64-windows/stratos_xr.dll"
owned "$proton/lib/wine/aarch64-unix/stratos_xr.so" unix-proton "$vr/aarch64-unix/stratos_xr.so"
''' + vr.TRACK2_BUILTINS)


def start(p, name, desktop=None):
    entry = f"{p.desktop}/{name}.desktop"
    if desktop is not None:
        p.put(entry, desktop)
    print(p.shell(shlex.join(["am", "start", "-W", "-n", phase1.IMMERSIVE,
                              "--ei", "container_id", str(p.id), "--es", "shortcut_path",
                              p.private("pwd") + "/" + entry, "--es", "shortcut_name", name])), flush=True)


def verified(report, log, host, views):
    # Restrict evidence to the last connection in this freshly started host.
    if "v3 bridge connected" not in host or not vr.verify_stratos(report, log):
        return False
    current = host.rsplit("v3 bridge connected", 1)[1]
    return (f"views={views} fps=" in report and
            re.search(rf"StratosXR frames=\d+ views={views} released=[1-9]\d+", log) is not None and
            re.search(rf"v3 draw success: drawn=\d{{3,}} frame=\d+ views={views} .*acquire=1 release=1", current) is not None and
            re.search(rf"v3 xrEndFrame success: submitted=\d{{3,}} drawn=\d+ frame=\d+ projections={views // 2}", current) is not None)


def select_runtime():
    # The sample waits for this handshake before its first loader call.
    vr.device(vr.WINE.replace("StratosUI.*steam", "explorer") + r'''
previous="$vr/direct/previous"
if test "$cur" != "$stratos_xr"; then
    printf '%s\n' "$cur" > "$previous"
    wine_reg add "$key" /v ActiveRuntime /t REG_SZ /d "$stratos_xr" /f >/dev/null
fi
test -s "$previous"
test "$(runtime)" = "$stratos_xr"
touch "$vr/direct/registry-ready"
''')


def append_dll_path(overrides, path):
    cur = overrides.get("WINEDLLPATH", "")
    parts = [x for x in cur.split(":") if x]
    if path not in parts:
        parts.append(path)
    overrides["WINEDLLPATH"] = ":".join(parts)


def apply_desktop_env(desktop: str, overrides: dict, keys) -> str:
    """Deterministically replace or append envVars keys without duplicate entries."""
    lines = desktop.splitlines()
    idx = -1
    for i, line in enumerate(lines):
        if line.startswith("envVars="):
            idx = i
            break
    if idx < 0:
        raise ValueError("Shortcut missing envVars= line")
    existing = lines[idx][len("envVars="):].split()
    selected = {k: overrides[k] for k in keys if k in overrides}
    for k, v in selected.items():
        if any(c.isspace() for c in k + v):
            raise ValueError(f"Invalid whitespace in env override {k}")
    out_tokens = []
    replaced = set()
    for tok in existing:
        k, sep, _ = tok.partition("=")
        if not sep:
            out_tokens.append(tok)
            continue
        if k in selected:
            if k not in replaced:
                out_tokens.append(f"{k}={selected[k]}")
                replaced.add(k)
        else:
            out_tokens.append(tok)
    for k in keys:
        if k in selected and k not in replaced:
            out_tokens.append(f"{k}={selected[k]}")
            replaced.add(k)
    lines[idx] = "envVars=" + " ".join(out_tokens)
    return "\n".join(lines) + "\n"


EVSHIM_FAST_SHA = "98b019e5c2d44d9ef3894f67b3798daea52f8cec2d6ff89f5d577b9624f2f1ab"
EVSHIM_FAST = "libstratos_evread.so"


def stage_fast_read(p, overrides):
    data = (vr.ROOT / "build/evshim-read/candidate.so").read_bytes()
    if hashlib.sha256(data).hexdigest() != EVSHIM_FAST_SHA:
        raise ValueError("Rebuild the pinned evshim read variant")
    root = p.private("pwd")
    original = root + "/files/imagefs/usr/lib/libevshim.so"
    dest = p.base + "/vr/direct/" + EVSHIM_FAST
    libs = overrides["LD_PRELOAD"].split(":")
    if libs.count(original) != 1 or any(EVSHIM_FAST in lib for lib in libs):
        raise ValueError("Unexpected evshim preload")
    window_fex.stage(dest, data)
    libs[libs.index(original)] = root + "/" + dest
    overrides["LD_PRELOAD"] = ":".join(libs)


def game_block_limit(desktop, limit):
    """Keep the Steam host at 500. The environment takes precedence over app JSON."""
    if type(limit) is not int or limit not in (128, 500):
        raise ValueError("Unsupported game block limit")
    env, = [line for line in desktop.splitlines() if line.startswith("envVars=")]
    tokens = env[8:].split()
    if ([t for t in tokens if t.startswith("FEX_MAXINST=")] != ["FEX_MAXINST=500"]
            or any(t.startswith("FEX_APP_CONFIG=") for t in tokens)):
        raise ValueError("Unexpected Direct FEX shortcut")
    filename = f"direct-block-{limit}.json"
    config = {"Config": {"MaxInst": "500"},
              "AppOverrides": {"FlightSimulator2024.exe": {"MaxInst": str(limit)}}}
    window_fex.stage(f"{window_fex.BASE}/{filename}", json.dumps(config).encode())
    tokens[tokens.index("FEX_MAXINST=500")] = f"FEX_APP_CONFIG=C:/stratos-xr/{filename}"
    return desktop.replace(env, "envVars=" + " ".join(tokens), 1)


FEX_DIRECT_CACHE_DIR = "fex-direct-oryon"
DEFAULT_VOLATILE_META = (
    "FlightSimulator2024.exe;d184000-e543a00:"
    "libcrypto-3-x64.dll:lib_json.dll:WwiseLibPCx64P.dll:Simplygon.dll:zstd.dll"
)


def game_fast_boot_config(desktop, *, game_tso="strict", disk_cache=False, l2_cache=True,
                          block_limit=500, volatile_meta=None):
    """Scope TSO relaxation, L1/L2 lookup cache, and FOZ disk cache strictly to FlightSimulator2024.exe."""
    if game_tso not in GAME_TSO_MODES or block_limit not in (128, 500):
        raise ValueError("Unsupported game fast-boot FEX setting")
    env, = [line for line in desktop.splitlines() if line.startswith("envVars=")]
    tokens = env[8:].split()
    if any(t.startswith("FEX_APP_CONFIG=") for t in tokens):
        raise ValueError("Conflicting FEX_APP_CONFIG in Direct shortcut")
    base_cfg = {
        "Multiblock": "1",
        "MaxInst": "500",
        "TSOEnabled": "1",
        "VectorTSOEnabled": "1",
        "MemcpySetTSOEnabled": "1",
        "HalfBarrierTSOEnabled": "0",
        "DiskCache": "0",
    }
    game_cfg = {
        "Multiblock": "1",
        "MaxInst": str(block_limit),
        "VolatileMetadata": "1",
        "DiskCache": "1" if disk_cache else "0",
    }
    if game_tso == "off":
        game_cfg.update(TSOEnabled="0", VectorTSOEnabled="0", MemcpySetTSOEnabled="0", HalfBarrierTSOEnabled="0")
    elif game_tso == "half":
        game_cfg.update(TSOEnabled="1", VectorTSOEnabled="0", MemcpySetTSOEnabled="0", HalfBarrierTSOEnabled="1")
    else:
        game_cfg.update(TSOEnabled="1", VectorTSOEnabled="1", MemcpySetTSOEnabled="1", HalfBarrierTSOEnabled="0")
    if l2_cache:
        game_cfg.update(DisableL2Cache="0", DynamicL1Cache="0")
    if volatile_meta:
        game_cfg["ExtendedVolatileMetadata"] = volatile_meta
    if disk_cache:
        window_fex.private(f"test ! -L {window_fex.BASE}/{FEX_DIRECT_CACHE_DIR} && mkdir -p {window_fex.BASE}/{FEX_DIRECT_CACHE_DIR}")
        game_cfg.update(
            DiskCacheFileMapping="1",
            DiskCachePath=f"C:/stratos-xr/{FEX_DIRECT_CACHE_DIR}/",
            DiskCachePruneStaleEntries="0",
            DiskCacheMaxFileSize="1073741824",
        )
    vol_tag = "-vol" if volatile_meta else ""
    filename = f"direct-fast-boot-{game_tso}-{int(bool(disk_cache))}-{int(bool(l2_cache))}-{block_limit}{vol_tag}.json"
    payload = json.dumps({"Config": base_cfg, "AppOverrides": {"FlightSimulator2024.exe": game_cfg}}, sort_keys=True).encode()
    window_fex.stage(f"{window_fex.BASE}/{filename}", payload)
    stripped_prefixes = [
        "FEX_TSOENABLED=", "FEX_VECTORTSOENABLED=", "FEX_MEMCPYSETTSOENABLED=",
        "FEX_HALFBARRIERTSOENABLED=", "FEX_VOLATILEMETADATA=",
        "FEX_MAXINST=", "FEX_MULTIBLOCK=",
    ]
    if disk_cache:
        stripped_prefixes.append("FEX_DISKCACHE=")
    stripped_tuple = tuple(stripped_prefixes)
    filtered = [t for t in tokens if not t.startswith(stripped_tuple)]
    if not disk_cache and not any(t.startswith("FEX_DISKCACHE=") for t in filtered):
        filtered.append("FEX_DISKCACHE=0")
    filtered.append(f"FEX_APP_CONFIG=C:/stratos-xr/{filename}")
    return desktop.replace(env, "envVars=" + " ".join(filtered), 1), filename


def stage_mf_pool(p, overrides):
    """Stage 4K IMFMediaBuffer recycling (stratosmfpool.dll) while keeping continuous hardware AVC + GPU color."""
    mf_data = window_mf_pool.artifact()
    direct_mf_pool.switch("prepare")
    direct_mf_pool.switch("stage", mf_data)
    print(direct_mf_pool.switch("install"))
    mf_rel = f"{p.base}/vr/direct/mf-pool"
    priv_root = p.private("pwd").strip()
    append_dll_path(overrides, f"{priv_root}/{mf_rel}")
    overrides["STRATOS_MF_POOL"] = "1"


def restore_experiment(p, entry, experiment, baseline):
    """The launcher consumes the shortcut before wait_game returns."""
    if p.private("cat " + entry) != experiment.strip():
        raise ValueError("Direct shortcut changed during launch experiment")
    p.put(entry, baseline.encode())


def stage_hardware_video(desktop):
    """Use the audited MediaCodec registry for normal, continuously decoded video."""
    env, = [line[8:] for line in desktop.splitlines() if line.startswith("envVars=")]
    if any(token.startswith(("GST_", "STRATOS_CODEC_", "MEDIACONV_", "STRATOS_BOOT_VIDEO_FREEZE="))
           for token in env.split()):
        raise ValueError("Conflicting Direct media configuration")
    directory, ranks, _ = window_hwvideo.stage_registry(gpu_color=True)
    return window_hwvideo.codec_settings(directory, ranks, gpu_color=True)


def verify_video(pid):
    def device(command):
        return subprocess.check_output(["adb", "shell", "-T", shlex.join(
            ["run-as", "com.winlator.cmod", "sh", "-ec", command])], timeout=20)

    evidence = collect_codec_evidence(pid, device, expected_color_sha256=window_hwvideo.COLOR_SHA256)
    print(json.dumps(evidence, indent=2))
    if not evidence["verified"]:
        raise SystemExit(1)


def stage_boot_video_freeze(p, overrides, *, quiet_logs=False):
    """Stage 4K boot video first-frame freeze (GStreamer + stratosmffreeze.dll) reversibly."""
    mf_data, mf_sha = window_mf_freeze.artifact()
    gst_plugin = window_hwvideo.hardware_plugin(boot_video_freeze=True)
    gst_sha = hashlib.sha256(gst_plugin).hexdigest()
    audio_dir = vr.ROOT / "build/gst-audio-only"
    audio = (audio_dir / "libgststratosavaudio.so").read_bytes()
    audio_sha = hashlib.sha256(audio).hexdigest()
    audit = (audio_dir / "strict-check").read_bytes()
    audit_sha = hashlib.sha256(audit).hexdigest()
    color = window_hwvideo.color_filter()
    color_sha = hashlib.sha256(color).hexdigest()

    # 1. Stage stratosmffreeze PE/unixlib pair + reversible system32/winegstreamer.dll swap
    mf_rel = f"{p.base}/vr/direct/mf-freeze"
    vr.device(f"""
test -f "$vr/.stratos-test"
mkdir -p "$vr/direct/mf-freeze/aarch64-windows" "$vr/direct/mf-freeze/aarch64-unix"
wg=.wine/drive_c/windows/system32/winegstreamer.dll
stock_bak=.window-1080/winegstreamer.stock.{window_mf_freeze.STOCK}
test -f "$wg" && test ! -L "$wg"
if ! test -f "$vr/direct/winegstreamer.before"; then
    cur_sha=$(sha256sum "$wg" | cut -c1-64)
    if test "$cur_sha" = {window_mf_freeze.STOCK}; then
        cp -p "$wg" "$vr/direct/winegstreamer.before.tmp"
    elif test -f "$stock_bak" && test ! -L "$stock_bak" && test "$(sha256sum "$stock_bak" | cut -c1-64)" = {window_mf_freeze.STOCK}; then
        cp -p "$stock_bak" "$vr/direct/winegstreamer.before.tmp"
    else
        echo "Unrecognized winegstreamer.dll without stock backup" >&2; exit 1
    fi
    mv -f "$vr/direct/winegstreamer.before.tmp" "$vr/direct/winegstreamer.before"
fi
test "$(sha256sum "$vr/direct/winegstreamer.before" | cut -c1-64)" = {window_mf_freeze.STOCK}
u="$vr/direct/mf-freeze/aarch64-unix/{window_mf_freeze.MODULE}.so"
test ! -L "$u"
if ! test -e "$u"; then
    cp -p "$proton/lib/wine/aarch64-unix/winegstreamer.so" "$u.tmp" && mv -f "$u.tmp" "$u"
fi
test "$(sha256sum "$u" | cut -c1-64)" = {window_mf_freeze.UNIX}
""")
    pe_dest = f"{mf_rel}/aarch64-windows/{window_mf_freeze.MODULE}.dll"
    p.put(pe_dest, mf_data)
    if p.private("sha256sum " + pe_dest).split()[0] != mf_sha:
        raise ValueError("stratosmffreeze staging failed")
    vr.device(f"""
wg=.wine/drive_c/windows/system32/winegstreamer.dll
cp "$vr/direct/mf-freeze/aarch64-windows/{window_mf_freeze.MODULE}.dll" "$wg.next"
test "$(sha256sum "$wg.next" | cut -c1-64)" = {mf_sha}
mv -f "$wg.next" "$wg"
""")

    # 2. Stage private GStreamer registry (4K freeze decoder + GPU NV12->BGRA + audio-only)
    gst_rel = f"{p.base}/vr/direct/gst-freeze"
    vr.device("""
test ! -L "$vr/direct/gst-freeze"
rm -rf "$vr/direct/gst-freeze"
mkdir -p "$vr/direct/gst-freeze/plugins" "$vr/direct/gst-freeze/empty"
""")
    p.put(f"{gst_rel}/plugins/libgststratos.so", gst_plugin)
    p.put(f"{gst_rel}/plugins/libgststratosavaudio.so", audio)
    p.put(f"{gst_rel}/plugins/libgstvideoconvertscale.so", color)
    p.put(f"{gst_rel}/audit", audit)
    modules = [m for m in window_hwvideo.MODULES.split() if m != "videoconvertscale"]
    gst_abs = vr.device(f"""
cd "$vr/direct/gst-freeze"
test "$(sha256sum plugins/libgststratos.so | cut -c1-64)" = {gst_sha}
test "$(sha256sum plugins/libgststratosavaudio.so | cut -c1-64)" = {audio_sha}
test "$(sha256sum plugins/libgstvideoconvertscale.so | cut -c1-64)" = {color_sha}
test "$(sha256sum audit | cut -c1-64)" = {audit_sha}
chmod 700 audit
for m in {" ".join(modules)}; do
    f="$image/usr/lib/gstreamer-1.0/libgst$m.so"
    test -f "$f"
    ln -s "$f" plugins/
done
export LD_LIBRARY_PATH="$image/usr/lib:/system/lib64" HOME="$image/home/xuser-4"
export GST_PLUGIN_SYSTEM_PATH="$PWD/empty" GST_PLUGIN_SYSTEM_PATH_1_0="$PWD/empty"
export GST_PLUGIN_PATH="$PWD/plugins" GST_PLUGIN_PATH_1_0="$PWD/plugins"
export GST_REGISTRY="$PWD/registry.bin" GST_REGISTRY_1_0="$PWD/registry.bin" GST_REGISTRY_FORK=no
export GST_PLUGIN_FEATURE_RANK={window_hwvideo.RANKS}
./audit >/dev/null
pwd
""").strip()
    priv_root = p.private("pwd").strip()
    append_dll_path(overrides, f"{priv_root}/{mf_rel}")
    overrides.update(
        STRATOS_BOOT_VIDEO_FREEZE="1",
        STRATOS_MF_POOL="1",
        STRATOS_CODEC_BINDER="1",
        GST_REGISTRY_FORK="no",
        GST_PLUGIN_FEATURE_RANK=window_hwvideo.RANKS,
        GST_DEBUG="none" if quiet_logs else "stratoscodec:3",
        GST_DEBUG_FILE=f"{gst_abs}/video-%p.log",
        GST_DEBUG_NO_COLOR="1",
        GST_PLUGIN_SYSTEM_PATH=f"{gst_abs}/empty",
        GST_PLUGIN_SYSTEM_PATH_1_0=f"{gst_abs}/empty",
        GST_PLUGIN_PATH=f"{gst_abs}/plugins",
        GST_PLUGIN_PATH_1_0=f"{gst_abs}/plugins",
        GST_REGISTRY=f"{gst_abs}/registry.bin",
        GST_REGISTRY_1_0=f"{gst_abs}/registry.bin",
    )


MIDDLEWARE_DLLS = ("zlib.dll", "GFSDK_Aftermath_Lib.x64.dll", "tobii_gameintegration_x64.dll")


def middleware_artifacts(names):
    mw_dir = vr.ROOT / "build/middleware-arm64ec"
    sha_lines = (mw_dir / "sha256.txt").read_text().splitlines()
    expected = {}
    for line in sha_lines:
        parts = line.split()
        if len(parts) >= 2:
            expected[Path(parts[1]).name] = parts[0]
    for name in names:
        if name not in expected:
            raise ValueError(f"Missing expected SHA-256 for {name}")
        blob = (mw_dir / name).read_bytes()
        if hashlib.sha256(blob).hexdigest() != expected[name] or blob[64:81] != b"Wine builtin DLL\0":
            raise ValueError(f"Invalid ARM64EC middleware artifact: {name}")
        yield name, blob, expected[name]


def stage_middleware_arm64ec(p, overrides):
    """Stage native ARM64EC middleware builtins into a private DLL path (leaves game tree untouched)."""
    vr.device('test -f "$vr/.stratos-test" && test ! -L "$vr/direct/middleware" && '
              'mkdir -p "$vr/direct/middleware/aarch64-windows"')
    dest_base = f"{p.base}/vr/direct/middleware"
    for name, blob, digest in middleware_artifacts(MIDDLEWARE_DLLS):
        dest = f"{dest_base}/aarch64-windows/{name}"
        p.put(dest, blob)
        if p.private("sha256sum " + dest).split()[0] != digest:
            raise ValueError(f"Staging failed for {name}")
    append_dll_path(overrides, p.private("pwd").strip() + "/" + dest_base)
    overrides["WINEDLLOVERRIDES"] += ";zlib,GFSDK_Aftermath_Lib.x64,tobii_gameintegration_x64=b,n"


def stage_arm64ec_zlib_only(p, overrides):
    """Expose only the verified zlib builtin from a dedicated xuser-4 directory."""
    if p.id != 4 or p.home != "files/imagefs/home/xuser-4":
        raise ValueError("Expected the isolated xuser-4 Direct profile")
    (name, blob, digest), = middleware_artifacts(("zlib.dll",))
    directory = f"{p.home}/direct-zlib-only"
    arch = f"{directory}/aarch64-windows"
    dest = f"{arch}/{name}"
    validate = f"""
test -f {p.home}/.stratos-ui-test
test "$(realpath {p.home})" = "$(pwd -P)/{p.home}"
test ! -L {directory}
test ! -L {arch}
mkdir -p {arch}
extra=$(find {directory} -mindepth 1 -maxdepth 1 ! -name aarch64-windows)
test -z "$extra"
extra=$(find {arch} -mindepth 1 -maxdepth 1 ! -name zlib.dll)
test -z "$extra"
test ! -L {dest}
if test -e {dest}; then test -f {dest}; fi
"""
    p.private(validate)
    p.put(dest, blob)
    if p.private(validate + f"sha256sum {dest}").split()[:1] != [digest]:
        raise ValueError("Staging failed for ARM64EC zlib")
    append_dll_path(overrides, p.private("pwd").strip() + "/" + directory)
    overrides["WINEDLLOVERRIDES"] += ";zlib=b,n"


def webview_environment(p, overrides):
    # Stage in a private search directory. Dock must load its native client first.
    client = "71b391fe9f3e2006cbc81a5c75eef3eb4186012deabfdb2c8b7e8d4850ecf640"
    out = vr.OUT / "webview"
    data = (out / "steamclient64.dll").read_bytes()
    if data[64:81] != b"Wine builtin DLL\0":
        raise ValueError("Missing Wine builtin signature")
    dest = p.base + "/vr/direct/client"
    vr.device(r'''
test -f "$vr/.stratos-test"
cd "$vr/direct"
test ! -L client
mkdir -p client
rm -f client/steamclient64.dll
src="../../../Program Files (x86)/Steam"
cp "$src/steamclient64.dll" ValveClient.tmp && mv -f ValveClient.tmp client/ValveClient.dll
cp "$src/tier0_s64.dll" "$src/vstdlib_s64.dll" client/
rm -f webview.cmd webview.ack
if test -s surface.log; then mv surface.log "surface.$(date +%s).log"; fi
''')
    if p.private(f"sha256sum {dest}/ValveClient.dll").split()[0] != client:
        raise ValueError("Unrecognized client build")
    p.put(dest + "/surface.pending", data)
    if p.private(f"sha256sum {dest}/surface.pending").split()[0] != hashlib.sha256(data).hexdigest():
        raise ValueError("WebView staging failed")
    vr.device('touch "$vr/direct/webview.enabled"')
    append_dll_path(overrides, p.private("pwd") + "/" + dest)


VFS_SHA256 = "8ae2523f3ac554fa3ca5b2b1c68db3dae896ffde6b7f739a2a0ad1855e52cf09"


def stage_vfs(p, overrides):
    name = "libstratos_vfs_cache.so"
    data = (vr.ROOT / "build/vfs-cache" / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != VFS_SHA256:
        raise ValueError("Unexpected VFS library. Rebuild and repeat the Wine lookup probe")
    dest = p.base + "/vr/direct/" + name
    p.private(f"test ! -L {dest} && test ! -e {dest}.tmp && test ! -L {dest}.tmp || exit 1")
    p.put(dest, data)
    if p.private("sha256sum " + dest).split()[0] != VFS_SHA256:
        raise ValueError("VFS staging failed")
    overrides["LD_PRELOAD"] += ":" + p.private("pwd") + "/" + dest
    overrides["STRATOS_VFS_CACHE"] = "1"


def verify_fex_profile(mode):
    # An Android PID is not the Win32 PID stored in the FEX counters.
    output = subprocess.check_output(["bash", str(vr.ROOT / "scripts/live-probe.sh"), "window"],
                                     text=True, timeout=25)
    match = re.search(r"^gamePid=([1-9][0-9]*) ", output, re.MULTILINE)
    if not match:
        raise ValueError("Cannot identify the current Wine game process")
    pid = int(match[1])
    _, counters = fex_profile_device.snapshot(["adb"], pid, mode)
    print(f"FEX {mode} verified for Wine PID {pid}, partial invalidations={counters['exec_pages']['partial']}")


def game(p, *, webview=False, vfs_cache=False, fex_mode=None, sr_mode="sgsr1",
         interp_mode="ptw-depth", spirv_cache=False, tso_mode="strict",
         jsc_baseline=False, jsc_regexp=False, uma_clamp=None, boot_video_freeze=False,
         mf_pool=False, fex_fast_boot=False, fex_game_tso="strict", fex_disk_cache=False, fex_l2_cache=True,
         fex_volatile_meta=False,
         arm64ec_middleware=False, arm64ec_zlib_only=False, quiet_logs=False, sleep_mirror=False,
         triple_ring=False, dxgi_fps_limit=None, boot_prime=False, fex_max_inst=None, evshim_fast_read=False,
         adb_cores=None, jit_origin=False, jit_scope=False):
    if arm64ec_middleware and arm64ec_zlib_only:
        raise ValueError("Choose at most one ARM64EC middleware option")
    if fex_max_inst is not None and (not fex_mode or fex_max_inst not in (128, 500)):
        raise ValueError("Use a profiled FEX run and a supported block limit")
    if fex_fast_boot and (not fex_mode or tso_mode != "strict"):
        raise ValueError("--fex-fast-boot requires --fex-mode and replaces global --tso-mode")
    if fex_volatile_meta and (not fex_fast_boot or fex_mode != "oryon-vol"):
        raise ValueError("--fex-volatile-meta requires --fex-fast-boot and --fex-mode oryon-vol")
    if boot_video_freeze and mf_pool:
        raise ValueError("Choose at most one winegstreamer media buffer mode")
    if jsc_regexp and not jsc_baseline:
        raise ValueError("--jsc-regexp requires --jsc-baseline")
    if jsc_baseline and not fex_mode:
        raise ValueError("--jsc-baseline requires --fex-mode (e.g. oryon-10x)")
    if fex_mode:
        if fex_mode not in fex_profile_device.EXEC_MODES:
            raise ValueError("Unsupported FEX execution profile")
        window_fex.check_build(fex_mode)
        window_fex.require_new_profile()
        if fex_mode == "oryon-ir":
            window_fex.private(f"test ! -e {window_fex.IR_FILE} && test ! -L {window_fex.IR_FILE} || exit 1")
    if jit_origin and jit_scope:
        raise ValueError("Choose one JIT diagnostic")
    diagnostic = jit_scope_trial if jit_scope else jit_origin_trial if jit_origin else None
    if diagnostic:
        diagnostic.require_staged()
    reset_shortcut = "" if diagnostic else (
        'cp -p "$vr/direct/steam.before" "$desktop.clean" && mv -f "$desktop.clean" "$desktop"\n'
    )
    digests = vr.verify_track2_artifacts()
    vr.device(r'''
test -f "$vr/.verified-stratos" && test -s "$vr/direct/previous" || exit 1
test -f "$vr/.stratos-test"
test -s "$vr/direct/d3d12core.dll"
grep -F -A2 '[Software\\Khronos\\OpenXR\\1]' .wine/system.reg | grep -Fxq '"ActiveRuntime"="C:\\stratos-xr\\vr\\stratos_xr.json"'
lib=.wine/drive_c/windows/system32/d3d12core.dll
test ! -L "$lib"
if ! test -f "$vr/direct/d3d12core.before"; then cp -p "$lib" "$vr/direct/d3d12core.before"; fi
cmp "$lib" "$vr/direct/d3d12core.before" || cmp "$lib" "$vr/direct/d3d12core.dll"
desktop=.wine/drive_c/users/xuser/Desktop/StratosSteam.desktop
if ! test -f "$vr/direct/steam.before"; then cp -p "$desktop" "$vr/direct/steam.before"; fi
''' + reset_shortcut)
    for name, dest in (("stratos_xr.dll", "windows/system32/stratos_xr.dll"),
                       ("libstratos_turnip_ahb.so", "stratos-xr/vr/libstratos_turnip_ahb.so"),
                       ("stratos_xr.json", "stratos-xr/vr/stratos_xr.json"),
                       ("d3d12core.dll", "stratos-xr/vr/direct/d3d12core.dll")):
        if p.private(f"sha256sum {p.drive}/{dest}").split()[0] != digests[name]:
            raise ValueError("Re-run the direct sample before launching MSFS")
    unix = vr.device('sha256sum "$proton/lib/wine/aarch64-unix/stratos_xr.so"').split()[0]
    if unix != digests["stratos_xr.so"]:
        raise ValueError("Unexpected StratosXR unixlib")
    apps = Path.home() / ".steam/steam/steamapps"
    steam.install(p)
    steam.prepare_redist(p, apps)
    if diagnostic:
        prepared = steam.prepare_game(p, apps, write_shortcut=False)
    else:
        steam.prepare_game(p, apps)
    if spirv_cache:
        vr.device('test ! -L "$vr/../vkd3d-spirv" && mkdir -p "$vr/../vkd3d-spirv"')
    entry = p.desktop + "/StratosSteam.desktop"
    desktop = prepared.decode() if diagnostic else p.private("cat " + entry)
    overrides = environment(
        p, sr_mode=sr_mode, interp_mode=interp_mode, spirv_cache=spirv_cache,
        tso_mode=tso_mode, jsc_baseline=jsc_baseline, jsc_regexp=jsc_regexp, uma_clamp=uma_clamp,
        quiet_logs=quiet_logs, sleep_mirror=sleep_mirror, triple_ring=triple_ring,
        dxgi_fps_limit=dxgi_fps_limit,
    )
    keys = ["WINEDLLOVERRIDES", "LD_PRELOAD", "XR_RUNTIME_JSON", "STRATOS_XR_AHB",
            "STRATOS_XR_SR_MODE", "STRATOS_XR_INTERP_MODE"]
    if diagnostic:
        overrides.update(diagnostic.ENV)
        keys.extend(diagnostic.ENV)
    if interp_mode == "qcom-appsw":
        keys.append("STRATOS_XR_SPACEWARP")
    if spirv_cache:
        keys.extend(["VKD3D_CONFIG", "VKD3D_DISABLE_EXTENSIONS", "VKD3D_SHADER_CACHE_PATH"])
    if uma_clamp is not None:
        keys.append("DXVK_CONFIG")
    if dxgi_fps_limit is not None:
        keys.append("VKD3D_FRAME_RATE")
    if tso_mode != "strict":
        keys.extend(["FEX_TSOENABLED", "FEX_VECTORTSOENABLED", "FEX_MEMCPYSETTSOENABLED",
                     "FEX_HALFBARRIERTSOENABLED"])
        if tso_mode == "relaxed":
            keys.append("FEX_VOLATILEMETADATA")
    if fex_mode:
        if "STRATOS_FEX_" in desktop or "FEX_PROFILESTATS=" in desktop:
            raise ValueError("Conflicting FEX profile")
        overrides.update(STRATOS_FEX_PROFILE_STATS="1", STRATOS_FEX_EXEC_PAGES="1")
        keys.extend(["STRATOS_FEX_PROFILE_STATS", "STRATOS_FEX_EXEC_PAGES"])
    if jsc_baseline:
        keys.extend(["JSC_useLLInt", "JSC_useJIT", "JSC_useDFGJIT", "JSC_useFTLJIT",
                     "JSC_useRegExpJIT", "JSC_useConcurrentJIT", "JSC_useConcurrentGC"])
    if vfs_cache:
        stage_vfs(p, overrides)
        keys.append("STRATOS_VFS_CACHE")
    if webview:
        webview_environment(p, overrides)
        if not quiet_logs:
            desktop = desktop.replace("stratosDiagnostics=0", "stratosDiagnostics=1")
            overrides["WINEDEBUG"] = "-all,err+module,err+mscoree"
            keys.append("WINEDEBUG")
    else:
        vr.device('rm -f "$vr/direct/webview.enabled"')
    if boot_video_freeze:
        stage_boot_video_freeze(p, overrides, quiet_logs=quiet_logs)
        keys.extend([
            "STRATOS_BOOT_VIDEO_FREEZE", "STRATOS_MF_POOL", "STRATOS_CODEC_BINDER",
            "GST_REGISTRY_FORK", "GST_PLUGIN_FEATURE_RANK", "GST_DEBUG", "GST_DEBUG_FILE",
            "GST_DEBUG_NO_COLOR", "GST_PLUGIN_SYSTEM_PATH", "GST_PLUGIN_SYSTEM_PATH_1_0",
            "GST_PLUGIN_PATH", "GST_PLUGIN_PATH_1_0", "GST_REGISTRY", "GST_REGISTRY_1_0",
        ])
    else:
        if mf_pool:
            stage_mf_pool(p, overrides)
            keys.append("STRATOS_MF_POOL")
        else:
            vr.device(r'''
if test -f "$vr/direct/winegstreamer.before"; then
    cp -p "$vr/direct/winegstreamer.before" .wine/drive_c/windows/system32/winegstreamer.dll.restore
    mv -f .wine/drive_c/windows/system32/winegstreamer.dll.restore .wine/drive_c/windows/system32/winegstreamer.dll
fi
''')
        media = stage_hardware_video(desktop)
        overrides.update(media)
        keys.extend(media)
    if arm64ec_middleware:
        stage_middleware_arm64ec(p, overrides)
    if "WINEDLLPATH" in overrides:
        keys.append("WINEDLLPATH")
    if quiet_logs:
        keys.extend(["VKD3D_DEBUG", "DXVK_LOG_LEVEL", "WINEDEBUG"])
    if sleep_mirror:
        keys.append("STRATOS_XR_SLEEP_MIRROR")
    if triple_ring:
        keys.append("STRATOS_XR_TRIPLE_RING")
    baseline = apply_desktop_env(desktop, overrides, keys)
    if arm64ec_zlib_only:
        stage_arm64ec_zlib_only(p, overrides)
        if "WINEDLLPATH" not in keys:
            keys.append("WINEDLLPATH")
    if evshim_fast_read:
        stage_fast_read(p, overrides)
    desktop = apply_desktop_env(desktop, overrides, keys)
    fast_boot_cfg = None
    if fex_fast_boot:
        desktop, fast_boot_cfg = game_fast_boot_config(
            desktop, game_tso=fex_game_tso, disk_cache=fex_disk_cache,
            l2_cache=fex_l2_cache, block_limit=fex_max_inst or 500,
            volatile_meta=DEFAULT_VOLATILE_META if fex_volatile_meta else None,
        )
    elif fex_max_inst is not None:
        desktop = game_block_limit(desktop, fex_max_inst)
    vr.device('''
lib=.wine/drive_c/windows/system32/d3d12core.dll
cp "$vr/direct/d3d12core.dll" "$lib.next" && mv -f "$lib.next" "$lib"
if test -s "$vr/../steam.txt"; then mv "$vr/../steam.txt" "$vr/direct/steam.$(date +%s).txt"; fi
: > "$vr/../steam.txt"
if test -f "$vr/stratos_xr.log"; then mv "$vr/stratos_xr.log" "$vr/direct/sample.$(date +%s).log"; fi
''')
    child = None
    try:
        if adb_cores:
            child = direct_cores.launch(p, entry, desktop, lambda: steam.request_session(p, "resume"),
                                        apply_desktop_env, mode=adb_cores)
        else:
            if diagnostic:
                diagnostic.publish_shortcut(desktop.encode())
            else:
                p.put(entry, desktop.encode())
            steam.request_session(p, "resume")
        if webview:
            activate_webview()
        expected_dxgi = overrides.get("DXVK_CONFIG", "dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120")
        wait_game(expected_dxgi=expected_dxgi, expected_fps=dxgi_fps_limit)
    finally:
        if evshim_fast_read or fex_max_inst is not None or fex_fast_boot or arm64ec_zlib_only:
            restore_experiment(p, entry, desktop, baseline)
    if evshim_fast_read:
        vr.device(r"""
pid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {print $1}')
grep -Fq '/vr/direct/libstratos_evread.so' "/proc/$pid/maps"
if grep -Fq '/libevshim.so' "/proc/$pid/maps"; then exit 1; fi
""")
        print("Verified fast evshim read path in MSFS.")
    if fast_boot_cfg is not None:
        vr.device(rf"""
pid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {{print $1}}')
tr '\000' '\n' < "/proc/$pid/environ" | grep -Fxq 'FEX_APP_CONFIG=C:/stratos-xr/{fast_boot_cfg}'
if tr '\000' '\n' < "/proc/$pid/environ" | grep -Eq '^FEX_(TSOENABLED|VECTORTSOENABLED|MEMCPYSETTSOENABLED|MAXINST)='; then exit 1; fi
""")
        print(f"Game environment verified fast-boot FEX profile {fast_boot_cfg}.")
    elif fex_max_inst is not None:
        vr.device(rf"""
pid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {{print $1}}')
tr '\000' '\n' < "/proc/$pid/environ" | grep -Fxq 'FEX_APP_CONFIG=C:/stratos-xr/direct-block-{fex_max_inst}.json'
if tr '\000' '\n' < "/proc/$pid/environ" | grep -q '^FEX_MAXINST='; then exit 1; fi
""")
        print(f"Game environment verified block profile {fex_max_inst}.")
    if boot_prime:
        probe_boot_prime()
    if vfs_cache:
        vr.device(r"""
pid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {print $1}')
grep -Fq '/vr/direct/libstratos_vfs_cache.so' "/proc/$pid/maps"
tr '\000' '\n' < "/proc/$pid/environ" | grep -Fxq 'STRATOS_VFS_CACHE=1'
""")
        print("Package cache mapped in MSFS.")
    wait_swapchain(quiet_logs=quiet_logs)
    if diagnostic:
        diagnostic.verify_live(pico_boot.read_identity(["adb"]).pid)
    if adb_cores == "prime":
        direct_cores.pin_main(p, pico_boot.read_identity)
    if fex_mode:
        verify_fex_profile(fex_mode)
    if child:
        direct_cores.finish(p, child)


def probe_boot_prime():
    """Request XR classification only. A consumed request does not prove CPU residency."""
    identity = pico_boot.read_identity(["adb"])
    request = '"$image/../stratos-boot-prime"'
    # Publish atomically and remove requests ignored by an older host APK.
    state = vr.device(f"""
set -C
f={request}
test ! -e "$f"
echo {identity.pid} > "$f.$$"
mv "$f.$$" "$f"
for i in $(seq 1 60); do
    if ! test -e "$f"; then echo consumed; exit 0; fi
    sleep .1
done
rm -f "$f"
echo timeout
""").strip()
    if state != "consumed" or pico_boot.read_identity(["adb"]) != identity:
        raise SystemExit("Boot Prime probe unconfirmed. Check the quad XR APK and current session.")
    print(f"Boot Prime probe consumed for PID {identity.pid}. Verify StratosPrimePin and scheduler traces.")


def activate_webview():
    # Dock must have opened the native client before Wine sees this builtin.
    # The game's unmodified Steam API loads the client later, after startup.
    for _ in range(150):
        state = vr.device(r'''
if grep -Eq 'shutdown-complete=1|probe-result=[1-9]' "$vr/../steam.txt"; then
    echo stopped
elif grep -q 'Steam_BLoggedOn=1' "$vr/../steam.txt"; then
    cd "$vr/direct/client"
    mv surface.pending steamclient64.dll
    echo active
fi
''').strip()
        if state == "active":
            print("WebView backend staged after native client startup.")
            return
        if state == "stopped":
            break
        time.sleep(0.25)
    raise SystemExit("Native client startup not confirmed")


def wait_game(expected_dxgi="dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120", *, expected_fps=None):
    # An Android activity may finish before Dock has even launched the title.
    if isinstance(expected_dxgi, (tuple, list)) and len(expected_dxgi) == 2:
        expected_dxgi = f"dxgi.maxDeviceMemory={int(expected_dxgi[0])};dxgi.maxSharedMemory={int(expected_dxgi[1])}"
    if not isinstance(expected_dxgi, str) or not re.fullmatch(
        r"dxgi\.maxDeviceMemory=\d+;dxgi\.maxSharedMemory=\d+", expected_dxgi
    ):
        raise ValueError("Invalid expected DXGI config")
    fps_check = ""
    if expected_fps is not None:
        if type(expected_fps) is not int or expected_fps not in DXGI_LIMITS:
            raise ValueError("Invalid expected DXGI frame rate")
        fps_check = rf"""tr '\000' '\n' < "/proc/$pid/environ" | grep -Fxq 'VKD3D_FRAME_RATE={expected_fps}'"""
    for _ in range(90):
        state = vr.device(r'''
if ps -A -o NAME | grep -qi 'steamwebhelper[.]exe$'; then exit 1; fi
pid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {print $1}')
if grep -Eq 'shutdown-complete=1|probe-result=[1-9]' "$vr/../steam.txt"; then echo stopped; exit 0; fi
if test -n "$pid" && grep -q 'launch-game-running=1' "$vr/../steam.txt"; then
    grep -q libmap_merge_shim.so "/proc/$pid/maps"
    grep -q libstratos_turnip_ahb.so "/proc/$pid/maps"
    tr '\000' '\n' < "/proc/$pid/environ" | grep -Fxq ''' + shlex.quote("DXVK_CONFIG=" + expected_dxgi) + r'''
    tr '\000' '\n' < "/proc/$pid/environ" | grep -Fxq 'STRATOS_XR_AHB=1'
    ''' + fps_check + r'''
    echo ready
fi
''')
        if state.strip() == "stopped":
            raise SystemExit("Steam client ended before MSFS startup")
        if state.strip() == "ready":
            vr.device(vr.MAP)
            print("MSFS process verified with both shims and UMA limits. XR session pending.")
            return
        time.sleep(1)
    raise SystemExit("Steam did not report a running MSFS process within 90 seconds")


def wait_swapchain(attempts=120, *, quiet_logs=False):
    # Steam reports running before the title finishes its single-threaded startup.
    # Only trust the current PID's graphics log (or Asobo frame>=1 report when VKD3D info logs are silenced).
    boot = subprocess.check_output(["adb", "shell", "awk '/^btime / {print $2}' /proc/stat"], text=True, timeout=10).strip()
    if not boot.isdecimal():
        raise ValueError("Missing boot time")
    quiet_clause = ""
    if quiet_logs:
        quiet_clause = r'''
rep=".wine/drive_c/users/xuser/AppData/Roaming/Microsoft Flight Simulator 2024/AsoboReport-RunningSession.txt"
if test -s "$rep" && test "$(stat -c %Y "$rep")" -ge "$start" && grep -Eq '^FrameCount=[1-9]' "$rep"; then
    echo graphics; exit 0
fi
'''
    for _ in range(attempts):
        state = vr.device(f"boot={boot}\n" + r'''
pid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {print $1}')
if test -z "$pid"; then echo ended; exit 0; fi
start=$(sed 's/^.*) //' "/proc/$pid/stat" | awk -v boot="$boot" -v hz="$(getconf CLK_TCK)" '{printf "%.0f", boot + int($20/hz)}')
file="$vr/../msfs-vkd3d.log"
if test -s "$file" && test "$(stat -c %Y "$file")" -ge "$start" && grep -q 'Creating swapchain' "$file"; then
    echo graphics; exit 0
fi
''' + quiet_clause).strip()
        if state == "graphics":
            print("Current MSFS launch reached D3D12 swapchain creation.")
            return
        if state == "ended":
            raise SystemExit("MSFS exited before creating a swapchain")
        time.sleep(1)
    raise SystemExit("No fresh MSFS swapchain. Defer Steam diagnostics.")


def network_probe():
    vr.device(r'''
test -f "$vr/.stratos-test"
ps -A -o NAME | grep -q 'stratos-xr.*dockhost[.]exe$'
f="$vr/../connectivity.txt"
if test -f "$f"; then mv "$f" "$vr/direct/net.$(date +%s).txt"; fi
cat > "$vr/direct/NetProbe.exe.tmp" && mv "$vr/direct/NetProbe.exe.tmp" "$vr/direct/NetProbe.exe"
''', (vr.OUT / "NetProbe.exe").read_bytes())
    vr.device("toybox nc -4 -u -q 1 -w 1 127.0.0.1 7946", vr.packet("net"))
    for _ in range(65):
        time.sleep(1)
        result = vr.device('cat "$vr/../connectivity.txt" 2>/dev/null || true')
        if "finished" in result:
            lines = re.findall(r"^host=(?:live|xbox|xsts) (?:http|winHttpError)=\d+$", result, re.M)
            print("\n".join(lines))
            if len(lines) != 3 or any("http=" not in line for line in lines):
                raise SystemExit("Incomplete HTTPS connectivity")
            return
    raise SystemExit("Network diagnostic timed out")


def html_probe(p):
    """Use an independent, unnumbered pipe. Never claim the game's AppID."""
    vr.device(r'''
test -f "$vr/.stratos-test"
ps -A -o NAME | grep -q 'stratos-xr.*dockhost[.]exe$'
if ps -A -o NAME | grep -qi 'steamwebhelper[.]exe$'; then exit 1; fi
cd "$vr/direct"
if test -f webview.enabled; then echo "Use --game for the native HTML probe" >&2; exit 1; fi
if test -f html-probe.txt; then mv html-probe.txt "html-probe.$(date +%s).txt"; fi
cat > HtmlProbe.exe.tmp && mv HtmlProbe.exe.tmp HtmlProbe.exe
''', (vr.OUT / "HtmlProbe.exe").read_bytes())
    since = p.shell("date '+%m-%d %H:%M:%S.000'")
    vr.device("toybox nc -4 -u -q 1 -w 1 127.0.0.1 7946", vr.packet("html"))
    fields = ("unnumbered", "shell_open_probe", "libraries", "client021", "pipe",
              "global_user", "html005", "html_init", "html_shutdown", "release_pipe")
    for _ in range(20):
        time.sleep(0.5)
        report = vr.device('cat "$vr/direct/html-probe.txt" 2>/dev/null || true')
        flags = dict(re.findall(r"^(\w+)=([01])$", report, re.M))
        if "release_pipe" in flags or flags.get("unnumbered") == "0":
            break
    print(" ".join(f"{k}={flags[k]}" for k in fields if k in flags))
    received = p.shell(f"logcat -d -T {shlex.quote(since)} -s StratosBrowser:V | grep -c 'probe received' || true")
    print("android_received=" + str(int(received.isdecimal() and int(received) > 0)))
    if not all(flags.get(k) == "1" for k in fields if k not in ("shell_open_probe", "html_init", "html_shutdown")):
        raise SystemExit("Incomplete Steam pipe diagnostic")
    if flags.get("html_init") != "1":
        raise SystemExit("ISteamHTMLSurface Init failed on the independent pipe")
    if flags.get("html_shutdown") != "1":
        raise SystemExit("HTML shutdown failed")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", default=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--game", action="store_true")
    mode.add_argument("--game-webview", action="store_true")
    mode.add_argument("--stereo", action="store_true")
    mode.add_argument("--html-probe", action="store_true")
    mode.add_argument("--network-probe", action="store_true")
    mode.add_argument("--verify-video", type=int, metavar="ANDROID_PID",
                      help="Verify live Qualcomm AVC output and Adreno color conversion in Direct MSFS")
    parser.add_argument("--vfs-cache", action="store_true",
                        help="Use the verified package directory cache during an MSFS run")
    parser.add_argument("--evshim-fast-read", action="store_true",
                        help="Try the standalone evshim descriptor check for this game launch")
    parser.add_argument("--fex-max-inst", type=int, choices=(128, 500),
                        help="Test FEX block limits with --fex-mode")
    parser.add_argument("--fex-mode", choices=fex_profile_device.EXEC_MODES,
                        help="Require a preinstalled, verified FEX DLL and a fresh private profile")
    parser.add_argument("--sr-mode", choices=tuple(vr.SR_MODES), default="sgsr1",
                        help="Host OpenXR super-resolution/sharpening mode")
    parser.add_argument("--interp-mode", choices=tuple(vr.INTERP_MODES), default="ptw-depth",
                        help="Host OpenXR depth-PTW or SpaceWarp interpolation mode")
    parser.add_argument("--spirv-cache", action="store_true",
                        help="Enable persistent serialized SPIR-V disk cache (disable shader_module_identifier)")
    parser.add_argument("--tso-mode", choices=TSO_MODES, default="strict",
                        help="FEX memory ordering mode. Non-strict modes are experimental.")
    parser.add_argument("--fex-fast-boot", action="store_true",
                        help="Scope FEX TSO policy, static L1/L2 lookup cache, and volatile metadata to MSFS 2024")
    parser.add_argument("--fex-game-tso", choices=GAME_TSO_MODES, default="strict",
                        help="Game-only TSO policy used with --fex-fast-boot (default: strict)")
    parser.add_argument("--fex-disk-cache", dest="fex_disk_cache", action="store_true", default=False,
                        help="Enable experimental FOZ disk cache inside --fex-fast-boot")
    parser.add_argument("--no-fex-disk-cache", dest="fex_disk_cache", action="store_false",
                        help="Keep FOZ disk cache disabled inside --fex-fast-boot (default)")
    parser.add_argument("--no-fex-l2-cache", dest="fex_l2_cache", action="store_false",
                        help="Keep default L1/L2 cache sizing inside --fex-fast-boot")
    parser.add_argument("--fex-volatile-meta", action="store_true",
                        help="Disable scalar TSO on Arxan unpacker RVA range and pure-compute middleware DLLs via ExtendedVolatileMetadata")
    parser.add_argument("--adb-cores", choices=("all", "prime", "turbo"),
                        help="B3110 debug Wine via run-as. Keep ADB connected. turbo partitions fast vs background cores.")
    parser.add_argument("--boot-prime", action="store_true",
                        help="Probe XR application-main classification at game creation (requires --quad-xr --boot-prime-probe APK)")
    parser.add_argument("--dxgi-fps-limit", type=int, choices=DXGI_LIMITS,
                        help="Limit vkd3d DXGI presentation for the entire game process, including after loading")
    parser.add_argument("--jsc-baseline", action="store_true",
                        help="Enable bounded CoherentGT JSC Baseline JIT (requires --fex-mode)")
    parser.add_argument("--jsc-regexp", action="store_true",
                        help="Enable CoherentGT JSC Yarr RegExp JIT alongside --jsc-baseline")
    parser.add_argument("--uma-clamp", nargs=2, type=int, metavar=("DEVICE_MIB", "SHARED_MIB"), default=None,
                        help="Override DXGI dedicated/shared VRAM budget (e.g. 2560 2560 to stop ZRAM thrashing)")
    parser.add_argument("--boot-video-freeze", action="store_true",
                        help="Enable 4K boot video first-frame freeze (GStreamer + stratosmffreeze.dll)")
    parser.add_argument("--mf-pool", action="store_true",
                        help="Recycle 4K IMFMediaBuffer frames (stratosmfpool.dll) while keeping continuous hardware AVC")
    middleware = parser.add_mutually_exclusive_group()
    middleware.add_argument("--arm64ec-middleware", action="store_true",
                            help="Enable native ARM64EC zlib + Aftermath/Tobii stubs via private WINEDLLPATH")
    middleware.add_argument("--arm64ec-zlib-only", action="store_true",
                            help="Enable only the native ARM64EC zlib builtin via an isolated WINEDLLPATH")
    parser.add_argument("--quiet-logs", action="store_true",
                        help="Silence per-frame VKD3D/DXVK/Wine debug log disk writes during benchmarks")
    parser.add_argument("--sleep-2d-mirror", action="store_true",
                        help="Automatically shrink 2D desktop mirror window while VR session is active")
    parser.add_argument("--triple-ring", action="store_true",
                        help="Use 3-ring AHB swapchain buffering to decouple guest submit from host 72Hz phase")
    jit_diagnostics = parser.add_mutually_exclusive_group()
    jit_diagnostics.add_argument("--jit-origin", action="store_true", help="Use the staged JIT-origin diagnostic in xuser-4")
    jit_diagnostics.add_argument("--jit-scope", action="store_true", help="Use the staged JIT-scope diagnostic in xuser-4")
    parser.add_argument("--10x", dest="preset_10x", action="store_true",
                        help="Enable 2D mirror sleep in VR and triple-ring AHB buffering. "
                             "Leaves startup experiments and UMA limits unchanged.")
    args = parser.parse_args(argv)
    if args.adb_cores and (args.boot_prime or args.game or args.network_probe or args.html_probe
                           or args.verify_video is not None or (args.adb_cores in ("prime", "turbo") and not args.game_webview)):
        parser.error("Use --adb-cores all for the sample, all/prime/turbo with --game-webview, without --boot-prime")
    if (args.jit_origin or args.jit_scope) and (not args.game_webview or args.fex_mode or args.adb_cores or args.boot_prime
                            or args.tso_mode != "strict" or args.fex_fast_boot or args.fex_disk_cache
                            or args.fex_volatile_meta or args.fex_max_inst or args.dxgi_fps_limit is not None
                            or args.mf_pool or args.boot_video_freeze or args.spirv_cache or args.vfs_cache
                            or args.evshim_fast_read or args.arm64ec_middleware or args.arm64ec_zlib_only
                            or args.uma_clamp is not None):
        mode = "--jit-scope" if args.jit_scope else "--jit-origin"
        parser.error(f"{mode} requires --game-webview with the normal startup configuration")
    if args.preset_10x:
        if not (args.game or args.game_webview):
            parser.error("--10x requires --game or --game-webview")
        args.sleep_2d_mirror = True
        args.triple_ring = True
    if args.fex_max_inst is not None and not args.fex_mode:
        parser.error("--fex-max-inst requires --fex-mode")
    if args.fex_fast_boot and (not args.fex_mode or args.tso_mode != "strict"):
        parser.error("--fex-fast-boot requires --fex-mode and default --tso-mode strict")
    if args.fex_volatile_meta and (not args.fex_fast_boot or args.fex_mode != "oryon-vol"):
        parser.error("--fex-volatile-meta requires --fex-fast-boot and --fex-mode oryon-vol")
    if args.boot_video_freeze and args.mf_pool:
        parser.error("--boot-video-freeze and --mf-pool are mutually exclusive")
    if args.jsc_regexp and not args.jsc_baseline:
        parser.error("--jsc-regexp requires --jsc-baseline")
    if args.fex_mode and not args.game_webview:
        parser.error("--fex-mode requires --game-webview")
    if args.jsc_baseline and not args.fex_mode:
        parser.error("--jsc-baseline requires --fex-mode")
    game_only = (args.evshim_fast_read or args.vfs_cache or args.spirv_cache or args.tso_mode != "strict" or
                 args.jsc_baseline or args.jsc_regexp or args.uma_clamp is not None or args.boot_video_freeze or
                 args.mf_pool or args.fex_fast_boot or
                 args.arm64ec_middleware or args.arm64ec_zlib_only or args.quiet_logs or args.sleep_2d_mirror or
                 args.dxgi_fps_limit is not None or args.boot_prime)
    if game_only and not (args.game or args.game_webview):
        parser.error("Game optimization flags require --game or --game-webview")
    return args


def main():
    args = parse_args()
    serial = subprocess.check_output(["adb", "get-serialno"], text=True).strip()
    if args.serial and args.serial != serial:
        raise ValueError("Set ANDROID_SERIAL to the target PICO device")
    if args.verify_video is not None:
        return verify_video(args.verify_video)
    p = phase1.Pico(serial, vr_test=True)
    if args.network_probe or args.html_probe:
        wait_swapchain(attempts=1)
    if args.network_probe:
        return network_probe()
    if args.html_probe:
        return html_probe(p)
    p.private("! pidof wineserver >/dev/null || exit 1")
    if p.shell(phase1.ACTIVE_DISPLAY):
        raise ValueError("Close the previous WinlatorXR display first")
    if args.game or args.game_webview:
        game(
            p, webview=args.game_webview, vfs_cache=args.vfs_cache, fex_mode=args.fex_mode,
            sr_mode=args.sr_mode, interp_mode=args.interp_mode, spirv_cache=args.spirv_cache,
            tso_mode=args.tso_mode, jsc_baseline=args.jsc_baseline, jsc_regexp=args.jsc_regexp,
            uma_clamp=args.uma_clamp, boot_video_freeze=args.boot_video_freeze,
            mf_pool=args.mf_pool, fex_fast_boot=args.fex_fast_boot, fex_game_tso=args.fex_game_tso,
            fex_disk_cache=args.fex_disk_cache, fex_l2_cache=args.fex_l2_cache,
            fex_volatile_meta=args.fex_volatile_meta,
            arm64ec_middleware=args.arm64ec_middleware, arm64ec_zlib_only=args.arm64ec_zlib_only,
            quiet_logs=args.quiet_logs, sleep_mirror=args.sleep_2d_mirror,
            triple_ring=args.triple_ring, dxgi_fps_limit=args.dxgi_fps_limit, boot_prime=args.boot_prime, adb_cores=args.adb_cores,
            fex_max_inst=args.fex_max_inst, evshim_fast_read=args.evshim_fast_read,
            **({"jit_origin": True} if args.jit_origin else {"jit_scope": True} if args.jit_scope else {}),
        )
        return
    stage(p)
    env = environment(p, sr_mode=args.sr_mode, interp_mode=args.interp_mode,
                      triple_ring=args.triple_ring)
    env["STRATOS_XR_WAIT_REGISTRY"] = "1"
    if args.stereo:
        env["STRATOS_XR_STEREO_PROBE"] = "1"
    entry = phase1.shortcut(p.id, False, diagnostics=True, host=r"vr\direct\hello_xr.exe",
                            extra_env=env, immersive=True)
    entry = entry.replace(b"Name=vr\\direct\\hello_xr", b"Name=StratosDirect").replace(
        b"StartupWMClass=vr\\direct\\hello_xr.exe", b"StartupWMClass=hello_xr.exe").replace(
        b"[Extra Data]", b"[Extra Data]\nexecArgs=-g D3D12")
    child = None
    if args.adb_cores:
        child = direct_cores.launch(p, p.desktop + "/StratosDirect.desktop", entry.decode(),
                                    lambda: start(p, "StratosDirect"), apply_desktop_env, sample=True)
    else:
        start(p, "StratosDirect", entry)
    for _ in range(30):
        if vr.device('test ! -s "$vr/hello.txt" || echo launched').strip():
            break
        time.sleep(0.5)
    else:
        raise ValueError("Direct sample did not start")
    pid = p.shell("pidof com.winlator.cmod:vr_process")
    if not pid.isdecimal():
        raise ValueError("Expected one active XR host")
    select_runtime()
    for _ in range(65):
        time.sleep(1)
        report = vr.device('cat "$vr/hello.txt" 2>/dev/null || true')
        if "ending test" in report:
            log = vr.device('tail -16 "$vr/stratos_xr.log" 2>/dev/null || true')
            host = p.shell(f"logcat -d --pid={pid} -s WxrDirect:V")
            if verified(report, log, host, 2 if args.stereo else 4):
                if not args.stereo:
                    vr.device('touch "$vr/.verified-stratos"')
                print(report[-700:], log)
                if child:
                    direct_cores.finish(p, child)
                return
    raise SystemExit("No verified direct session. Inspect hello.txt and logcat.")


if __name__ == "__main__":
    main()
