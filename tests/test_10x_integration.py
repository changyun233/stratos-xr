import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import steam, window_1080 as w1080, window_capture as wcap, window_fps as wfps

ROOT = Path(__file__).resolve().parent.parent


class TestSteam10xFlags(unittest.TestCase):
    def test_default_profile_unchanged(self):
        raw = steam.profile(4, True).decode("utf-8")
        self.assertIn("FEX_TSOENABLED=1", raw)
        self.assertIn("JSC_useJIT=false", raw)
        self.assertNotIn("FEX_VOLATILEMETADATA=", raw)
        self.assertNotIn("STRATOS_FEX_EXEC_PAGES=", raw)
        self.assertNotIn("STRATOS_VFS_CACHE=", raw)
        self.assertNotIn("STRATOS_BOOT_VIDEO_FREEZE=", raw)

    def test_all_10x_opt_in_flags(self):
        raw = steam.profile(
            4,
            True,
            tso_relaxed=True,
            fex_oryon_10x=True,
            jsc_baseline=True,
            vfs_cache=True,
            boot_video_freeze=True,
        ).decode("utf-8")
        for token in (
            "FEX_TSOENABLED=0",
            "FEX_VECTORTSOENABLED=0",
            "FEX_MEMCPYSETTSOENABLED=0",
            "FEX_HALFBARRIERTSOENABLED=0",
            "FEX_VOLATILEMETADATA=1",
            "STRATOS_FEX_PROFILE_STATS=1",
            "STRATOS_FEX_EXEC_PAGES=1",
            "JSC_useLLInt=true",
            "JSC_useJIT=true",
            "JSC_useDFGJIT=false",
            "JSC_useFTLJIT=false",
            "STRATOS_VFS_CACHE=1",
            "STRATOS_BOOT_VIDEO_FREEZE=1",
        ):
            self.assertIn(token, raw)

    def test_jsc_baseline_requires_exec_pages(self):
        with self.assertRaises(ValueError):
            steam.profile(4, True, jsc_baseline=True)

    def test_10x_flags_require_login(self):
        with self.assertRaises(ValueError):
            steam.profile(4, False, tso_relaxed=True)


class TestWindow1080Flags(unittest.TestCase):
    BASE_DESKTOP = (
        b"[Desktop Entry]\n"
        b"Exec=env WINEPREFIX=/x StratosUITest.exe\n"
        b"envVars=DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120 "
        b"FEX_APP_CONFIG=C:/stratos-xr/fex-view.json "
        b"LD_PRELOAD=libstratos_pages.so:libmap_merge_shim.so "
        b"VKD3D_CONFIG=no_upload_hvv VKD3D_DEBUG=info "
        b"VKD3D_LOG_FILE=C:\\stratos-xr\\msfs-vkd3d.log\n"
        b"[Extra Data]\n"
        b"screenSize=1280x720\n"
        b"stratosWindow=1\n"
        b"mapMergeShim=1\n"
        b"container_id=4\n"
    )

    def test_fex_mode_oryon_10x_and_exclusions(self):
        self.assertEqual(w1080.fex_mode(False, None, oryon_10x=True), "oryon-10x")
        with self.assertRaises(ValueError):
            w1080.fex_mode(True, None, oryon_10x=True)
        with self.assertRaises(ValueError):
            w1080.fex_mode(False, None, private_exec=True, oryon_10x=True)

    def test_shortcut_oryon_tso_jsc(self):
        out = w1080.shortcut(self.BASE_DESKTOP, tso_relaxed=True, oryon_10x=True, jsc_baseline=True)
        for token in (
            b"STRATOS_FEX_PROFILE_STATS=1",
            b"STRATOS_FEX_EXEC_PAGES=1",
            b"FEX_TSOENABLED=0",
            b"FEX_VECTORTSOENABLED=0",
            b"FEX_MEMCPYSETTSOENABLED=0",
            b"FEX_HALFBARRIERTSOENABLED=0",
            b"FEX_VOLATILEMETADATA=1",
            b"JSC_useLLInt=true",
            b"JSC_useJIT=true",
            b"JSC_useDFGJIT=false",
            b"JSC_useFTLJIT=false",
        ):
            self.assertIn(token, out)

    def test_shortcut_rejects_jsc_baseline_without_exec_pages(self):
        with self.assertRaises(ValueError):
            w1080.shortcut(self.BASE_DESKTOP, jsc_baseline=True)

    def test_shortcut_replaces_existing_tso_and_jsc(self):
        existing = self.BASE_DESKTOP.replace(
            b"VKD3D_DEBUG=info",
            b"VKD3D_DEBUG=info FEX_TSOENABLED=1 FEX_VECTORTSOENABLED=1 FEX_MEMCPYSETTSOENABLED=1 "
            b"FEX_HALFBARRIERTSOENABLED=0 JSC_useLLInt=true JSC_useJIT=false JSC_useRegExpJIT=false "
            b"JSC_useConcurrentJIT=false JSC_useConcurrentGC=false",
        )
        out = w1080.shortcut(existing, tso_relaxed=True, oryon_10x=True, jsc_baseline=True)
        env_line = [l for l in out.splitlines() if l.startswith(b"envVars=")][0]
        tokens = env_line[len(b"envVars="):].split()
        # No duplicates and exact relaxed/baseline values win.
        keys = [t.partition(b"=")[0] for t in tokens]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn(b"FEX_TSOENABLED=0", tokens)
        self.assertNotIn(b"FEX_TSOENABLED=1", tokens)
        self.assertIn(b"FEX_VECTORTSOENABLED=0", tokens)
        self.assertIn(b"FEX_MEMCPYSETTSOENABLED=0", tokens)
        self.assertIn(b"FEX_VOLATILEMETADATA=1", tokens)
        self.assertIn(b"JSC_useJIT=true", tokens)
        self.assertNotIn(b"JSC_useJIT=false", tokens)
        self.assertIn(b"JSC_useDFGJIT=false", tokens)
        self.assertIn(b"JSC_useFTLJIT=false", tokens)

    def test_launch_freeze_conflicts_with_mf_pool(self):
        with self.assertRaises(ValueError):
            w1080.launch(boot_video_freeze=True, mf_pool=True, gpu_color=True, conversion_meta=True, steam_tray=True)

    def test_launch_jsc_baseline_requires_oryon_or_private_exec(self):
        with self.assertRaises(ValueError):
            w1080.launch(jsc_baseline=True)

    def test_launch_calls_dynamic_activators(self):
        from scripts import window_hwvideo, window_mf_freeze, window_vfs_cache
        with tempfile.TemporaryDirectory() as tmp:
            fake_so = Path(tmp) / "libstratos_vfs_cache.so"
            fake_so.write_bytes(b"ELF")
            vfs_calls, freeze_calls, staged, prepared = [], [], [], []
            with patch.object(w1080, "check_build"), \
                 patch.object(w1080, "require_new_profile") as fresh, \
                 patch.object(w1080, "check_container_overrides"), \
                 patch.object(w1080, "private", side_effect=[
                     w1080.shortcut(self.BASE_DESKTOP),
                     self.BASE_DESKTOP,
                     b"Version 66\n{Video\n\tResolution 1920 1080\n\tFullScreenResolution 1920 1080\n"
                     b"\tFullscreenBorderless 1\n\tPrimaryScaling 1.000000\n\tSecondaryScaling 1.000000\n"
                     b"\tDynamicSettings 0\n\tFrameGeneration NONE\n\tFrameLimiter 0\n\tAntiAliasing TAA\n}\n",
                     b"",
                     b"",
                     b"/data/user/0/com.winlator.cmod",
                 ]), \
                 patch.object(w1080, "alternate", return_value=(b"MZ", "0" * 64)), \
                 patch.object(w1080, "start_shortcut"), \
                 patch.object(w1080, "remote_library", side_effect=lambda n, d: (staged.append((n, d)), "/data/x/" + n)[1]), \
                 patch.object(window_vfs_cache, "SO", fake_so), \
                 patch.object(window_vfs_cache, "activate", side_effect=lambda b, remote: (vfs_calls.append(remote), b + b"#VFS\n")[1]), \
                 patch.object(window_mf_freeze, "activate", side_effect=lambda b: (freeze_calls.append(True), b + b"#FREEZE\n")[1]), \
                 patch.object(window_hwvideo, "prepare", side_effect=lambda b, **kw: (prepared.append(kw), ("e.desktop", "n"))[1]):
                w1080.launch(oryon_10x=True, tso_relaxed=True, jsc_baseline=True, vfs_cache=True, boot_video_freeze=True)
            self.assertEqual(len(freeze_calls), 1)
            fresh.assert_called_once_with()
            self.assertEqual(vfs_calls, ["/data/x/libstratos_vfs_cache.so"])
            # The library is always staged from the local build before it is referenced.
            self.assertEqual(staged, [("libstratos_vfs_cache.so", b"ELF")])
            self.assertTrue(prepared[0]["boot_video_freeze"])

    def test_ahb_activate_preload_and_env(self):
        entry = b"[x]\nenvVars=A=1 LD_PRELOAD=/p/libmap_merge_shim.so B=2\n"
        out = w1080.ahb_activate(entry, "/p/libstratos_turnip_ahb.so")
        self.assertIn(b"LD_PRELOAD=/p/libmap_merge_shim.so:/p/libstratos_turnip_ahb.so", out)
        self.assertTrue(out.rstrip().endswith(b"STRATOS_XR_AHB=1"))
        bare = w1080.ahb_activate(b"envVars=A=1\n", "/p/a.so")
        self.assertIn(b"LD_PRELOAD=/p/a.so", bare)
        for bad in (entry + b"envVars=x\n", b"envVars=STRATOS_XR_AHB=0\n", b"nothing\n"):
            with self.assertRaises(ValueError):
                w1080.ahb_activate(bad, "/p/a.so")
        with self.assertRaises(ValueError):
            w1080.ahb_activate(entry, "relative path")

    def test_stage_library_replaces_and_checks_sha(self):
        with patch.object(w1080, "private") as send:
            w1080.stage_library("stratos-xr/x.so", b"abc")
        script, data = send.call_args.args
        self.assertEqual(data, b"abc")
        self.assertIn("mv -f", script)
        self.assertIn(w1080.sha(b"abc"), script)

    def test_launch_stratos_ahb_stages_local_build(self):
        from scripts import window_hwvideo
        with tempfile.TemporaryDirectory() as tmp:
            staged = []
            fake = Path(tmp) / "x.so"
            fake.write_bytes(b"AHB")
            real_root = w1080.ROOT
            with patch.object(w1080, "check_build"), \
                 patch.object(w1080, "require_new_profile") as fresh, \
                 patch.object(w1080, "check_container_overrides"), \
                 patch.object(w1080, "private", side_effect=[
                     w1080.shortcut(self.BASE_DESKTOP), self.BASE_DESKTOP,
                     b"Version 66\n{Video\n\tResolution 1920 1080\n\tFullScreenResolution 1920 1080\n"
                     b"\tFullscreenBorderless 1\n\tPrimaryScaling 1.000000\n\tSecondaryScaling 1.000000\n"
                     b"\tDynamicSettings 0\n\tFrameGeneration NONE\n\tFrameLimiter 0\n\tAntiAliasing TAA\n}\n",
                     b"", b"", b"/data/user/0/com.winlator.cmod"]), \
                 patch.object(w1080, "alternate", return_value=(b"MZ", "0" * 64)), \
                 patch.object(w1080, "start_shortcut"), \
                 patch.object(w1080, "remote_library", side_effect=lambda n, d: (staged.append((n, d)), "/data/x/" + n)[1]), \
                 patch.object(window_hwvideo, "prepare", return_value=("e.desktop", "n")) as prep, \
                 patch.object(Path, "is_file", return_value=True), \
                 patch.object(Path, "read_bytes", return_value=b"AHB"):
                w1080.launch(stratos_ahb=True)
            self.assertEqual(staged, [("libstratos_turnip_ahb.so", b"AHB")])
            self.assertEqual(real_root, w1080.ROOT)
            prep.assert_called_once()


class TestHardwarePluginFreeze(unittest.TestCase):
    def test_freeze_plugin_selection_and_conflicts(self):
        from scripts import window_hwvideo as hw
        plain = hw.hardware_plugin(boot_video_freeze=True)
        self.assertIn(b"Cannot share frozen video frame buffer", plain)
        self.assertNotIn(b"converter-meta in=", plain)
        meta = hw.hardware_plugin(conversion_meta=True, boot_video_freeze=True)
        self.assertIn(b"converter-meta in=", meta)
        self.assertIn(b"Cannot share frozen video frame buffer", meta)
        self.assertNotIn(b"Cannot share frozen video frame buffer", hw.hardware_plugin())
        with self.assertRaises(ValueError):
            hw.hardware_plugin(conversion_trace=True, boot_video_freeze=True)
        with self.assertRaises(ValueError):
            hw.hardware_plugin(conversion_meta=True, heap_sample=True, boot_video_freeze=True)


class TestIdleCapGuards(unittest.TestCase):
    def test_window_fps_active_only_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            present = t / "window-present-1-1-1.csv"
            idle = t / "idle.csv"
            # 10 active frames @ 50ms (20 FPS), then 10 idle frames @ 100ms (10 FPS)
            rows = ["present_count,timestamp_ns,width,height,buffer_width,buffer_height"]
            ts = 1_000_000_000
            for i in range(1, 12):
                rows.append(f"{i},{ts},1920,1080,1920,1080")
                ts += 50_000_000
            for i in range(12, 22):
                rows.append(f"{i},{ts},1920,1080,1920,1080")
                ts += 100_000_000
            present.write_text("\n".join(rows) + "\n")

            idle_rows = ["timestamp_ns,foreground,thread_focus,minimized,last_input_age_ms"]
            idle_rows.append(f"{1_000_000_000},1,1,0,50000")
            idle_rows.append(f"{1_500_000_000},1,1,0,50500")
            idle_rows.append(f"{1_550_000_000},1,1,0,60050")
            idle_rows.append(f"{2_550_000_000},1,1,0,61050")
            idle.write_text("\n".join(idle_rows) + "\n")

            report = wfps.analyze(present, max_idle_age_ms=59000, idle_csv=idle)
            self.assertIn("active_only", report)
            ao = report["active_only"]
            self.assertEqual(ao["interval_count"], 10)
            self.assertAlmostEqual(ao["average_fps"], 20.0, places=3)
            self.assertAlmostEqual(ao["slowest_25_percent_fps"], 20.0, places=3)
            self.assertEqual(ao["dropped_intervals"], 10)

            with self.assertRaises(ValueError):
                wfps.analyze(present, max_idle_age_ms=59000)

    def test_capture_keep_alive_validation(self):
        for bad in (0, 5, 56, 60, -1):
            with self.assertRaises(ValueError):
                wcap.capture(1, "window-present-1-1-1.csv", "main-menu", keep_alive_sec=bad)


class TestAndroidAndPatchArtifacts(unittest.TestCase):
    def test_pico_exclusive_prime_patch_contents(self):
        txt = (ROOT / "patches/winlatorxr/pico-exclusive-prime.patch").read_text()
        for needle in (
            "com.picovr.permission.EYE_TRACKING",
            "picovr.software.eyetracking",
            'android:name="enable_eyetracking" android:value="1"',
            "com.picovr.intent.category.VR",
            "xr/xr_prime_pin.c",
            "engine->RenderThreadId = gettid();",
            "stratos_prime_pin_apply",
            "STRATOS_XBOX_OAUTH_CALLBACK_PORT",
        ):
            self.assertIn(needle, txt)

    def test_xr_prime_pin_strict_xr_resolved_check(self):
        src = (ROOT / "tools/android/xr_prime_pin.c").read_text()
        self.assertIn("res.resolved_xr_fn == 1u", src)
        self.assertIn("XR_SUCCEEDED(res.winmain_xr_result)", src)
        self.assertIn("XR_SUCCEEDED(res.render_xr_result)", src)
        self.assertIn("stratos_find_wine_msfs_pid", src)

        build_pico = (ROOT / "scripts/build-pico.sh").read_text()
        _, branch, rest = build_pico.partition("elif [[ $work == build/wxr-quad-xr ]]")
        self.assertTrue(branch, "quad build branch missing")
        quad_block = rest.split("\nelif ", 1)[0]
        self.assertIn("STRATOS_EXCLUSIVE_PRIME=1", quad_block)

        quad_patch = (ROOT / "patches/winlatorxr/pico-quad-sr-depth.patch").read_text()
        for needle in (
            "XR_TYPE_COMPOSITION_LAYER_DEPTH_INFO_KHR",
            "g_v3_send_lock",
            "WXR_DIRECT_V3_MAX_RING_SIZE",
            "prime_pin(v3 try=",
        ):
            self.assertIn(needle, quad_patch)

    def test_loading_overlay_requires_quad_apk(self):
        for flags in ([], ["--quad-xr", "--native-only"], ["--window-observe"]):
            result = subprocess.run(["bash", ROOT / "scripts/build-pico.sh", "--game-loading", *flags],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertIn("--game-loading requires a --quad-xr APK build", result.stderr)

    def test_loading_overlay_uses_game_shortcut(self):
        overlay = (ROOT / "patches/winlatorxr/direct-game-loading.patch").read_text()
        steam_activity = (ROOT / "tools/android/StratosSteamActivity.java").read_text()
        self.assertIn('"/StratosSteam.desktop"', overlay)
        self.assertIn('/StratosSteam.desktop"', steam_activity)
        self.assertNotIn('"/StratosDirect.desktop"', overlay)

    def test_xr_prime_pin_matches_winmain_z_asan(self):
        openxr_inc = ROOT / "external/WinlatorXR/app/src/main/cpp/OpenXR-SDK/include"
        if not (openxr_inc / "openxr/openxr.h").is_file():
            self.skipTest("OpenXR headers not initialized")
        c_src = r"""
#define _GNU_SOURCE
#include <assert.h>
#include <pthread.h>
#include <unistd.h>
#include "xr_prime_pin.h"

XrResult XRAPI_CALL xrGetInstanceProcAddr(XrInstance inst, const char *name, PFN_xrVoidFunction *fn) {
    (void)inst; (void)name;
    if (fn) *fn = NULL;
    return XR_ERROR_FUNCTION_UNSUPPORTED;
}

struct worker_sync {
    const char *comm;
    pthread_barrier_t ready;
    pthread_barrier_t done;
};

static void *worker_fn(void *arg) {
    struct worker_sync *ws = (struct worker_sync *)arg;
    assert(pthread_setname_np(pthread_self(), ws->comm) == 0);
    pthread_barrier_wait(&ws->ready);
    pthread_barrier_wait(&ws->done);
    return NULL;
}

int main(void) {
    struct worker_sync w1 = { .comm = "ACE: WinMain_Z " };
    struct worker_sync w2 = { .comm = "ACE: Render Thr" };
    assert(pthread_barrier_init(&w1.ready, NULL, 2) == 0);
    assert(pthread_barrier_init(&w1.done, NULL, 2) == 0);
    assert(pthread_barrier_init(&w2.ready, NULL, 2) == 0);
    assert(pthread_barrier_init(&w2.done, NULL, 2) == 0);
    pthread_t t1, t2;
    assert(pthread_create(&t1, NULL, worker_fn, &w1) == 0);
    assert(pthread_create(&t2, NULL, worker_fn, &w2) == 0);
    pthread_barrier_wait(&w1.ready);
    pthread_barrier_wait(&w2.ready);

    uint32_t wm_tid = 0, rt_tid = 0;
    assert(stratos_find_msfs_tids((uint32_t)getpid(), &wm_tid, &rt_tid) == 0);
    assert(wm_tid != 0 && rt_tid != 0 && wm_tid != rt_tid);

    pthread_barrier_wait(&w1.done);
    pthread_barrier_wait(&w2.done);
    pthread_join(t1, NULL);
    pthread_join(t2, NULL);
    pthread_barrier_destroy(&w1.ready);
    pthread_barrier_destroy(&w1.done);
    pthread_barrier_destroy(&w2.ready);
    pthread_barrier_destroy(&w2.done);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            test_c = t / "prime_test.c"
            test_bin = t / "prime_test"
            test_c.write_text(c_src)
            subprocess.run(
                [
                    "clang", "-std=c11", "-O1", "-g",
                    "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                    "-Wall", "-Wextra", "-Werror",
                    f"-I{ROOT / 'tools/android'}",
                    f"-I{openxr_inc}",
                    str(ROOT / "tools/android/xr_prime_pin.c"),
                    str(test_c),
                    "-lpthread",
                    "-o", str(test_bin),
                ],
                check=True,
            )
            subprocess.run([str(test_bin)], check=True)

    def test_java_auth_classes_and_callback_validation(self):
        android_jar = ROOT / "build/android-sdk/platforms/android-34/android.jar"
        if not android_jar.is_file():
            self.skipTest("android.jar not available")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            subprocess.run(
                [
                    "/usr/lib/jvm/java-17-openjdk/bin/javac",
                    "-cp",
                    str(android_jar),
                    "-d",
                    str(out),
                    str(ROOT / "tools/android/StratosLoginUri.java"),
                    str(ROOT / "tools/android/StratosBrowser.java"),
                    str(ROOT / "tools/android/StratosSessionStore.java"),
                    str(ROOT / "tests/StratosLoginUriTest.java"),
                ],
                check=True,
            )
            subprocess.run(
                [
                    "/usr/lib/jvm/java-17-openjdk/bin/java",
                    "-cp",
                    str(out),
                    "com.winlator.cmod.StratosLoginUriTest",
                ],
                check=True,
            )
        store_src = (ROOT / "tools/android/StratosSessionStore.java").read_text()
        for fn in ("saveXboxGrant", "loadXboxGrant", "clearXboxGrant"):
            self.assertIn(fn, store_src)
        browser_src = (ROOT / "tools/android/StratosBrowser.java").read_text()
        self.assertIn("receiveCallback", browser_src)
        self.assertIn("getCallbackPort", browser_src)


if __name__ == "__main__":
    unittest.main()
