#define _GNU_SOURCE
#include "xr_prime_pin.h"

#include <dirent.h>
#include <errno.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __ANDROID__
#include <android/log.h>
#define LOG_TAG "StratosPrimePin"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__)
#define LOGW(...) __android_log_print(ANDROID_LOG_WARN, LOG_TAG, __VA_ARGS__)
#else
#define LOGI(...) do { fprintf(stderr, "[I] StratosPrimePin: "); fprintf(stderr, __VA_ARGS__); fprintf(stderr, "\n"); } while (0)
#define LOGW(...) do { fprintf(stderr, "[W] StratosPrimePin: "); fprintf(stderr, __VA_ARGS__); fprintf(stderr, "\n"); } while (0)
#endif

static void strip_newline(char *s) {
    size_t n = strlen(s);
    while (n > 0 && (s[n - 1] == '\n' || s[n - 1] == '\r')) {
        s[--n] = '\0';
    }
}

static uint32_t cpuset_to_mask32(const cpu_set_t *set) {
    uint32_t mask = 0;
    for (int cpu = 0; cpu < 32; ++cpu) {
        if (CPU_ISSET(cpu, set)) {
            mask |= (1u << cpu);
        }
    }
    return mask;
}

uint32_t stratos_find_wine_msfs_pid(void) {
    DIR *dir = opendir("/proc");
    if (!dir) return 0;

    uint32_t found = 0;
    struct dirent *ent;
    while ((ent = readdir(dir)) != NULL) {
        if (ent->d_name[0] < '0' || ent->d_name[0] > '9') continue;
        char *endp = NULL;
        unsigned long pid_ul = strtoul(ent->d_name, &endp, 10);
        if (!endp || *endp != '\0' || pid_ul == 0 || pid_ul > 0xFFFFFFFFul) continue;

        char path[64];
        int pn = snprintf(path, sizeof(path), "/proc/%s/cmdline", ent->d_name);
        if (pn <= 0 || (size_t)pn >= sizeof(path)) continue;

        FILE *f = fopen(path, "rb");
        if (!f) continue;
        char buf[512];
        size_t nr = fread(buf, 1, sizeof(buf) - 1, f);
        fclose(f);
        if (nr == 0) continue;
        buf[nr] = '\0';
        for (size_t i = 0; i < nr; ++i) {
            if (buf[i] == '\0') buf[i] = ' ';
        }
        if (strstr(buf, "FlightSimulator2024.exe") != NULL) {
            found = (uint32_t)pid_ul;
            break;
        }
    }

    closedir(dir);
    return found;
}

int stratos_find_msfs_tids(uint32_t wine_pid,
                           uint32_t *out_winmain_tid,
                           uint32_t *out_render_tid) {
    if (out_winmain_tid) *out_winmain_tid = 0;
    if (out_render_tid)  *out_render_tid = 0;
    if (wine_pid == 0) return -EINVAL;

    char task_dir[64];
    int n = snprintf(task_dir, sizeof(task_dir), "/proc/%u/task", wine_pid);
    if (n <= 0 || (size_t)n >= sizeof(task_dir)) return -EINVAL;

    DIR *dir = opendir(task_dir);
    if (!dir) return -errno;

    uint32_t found_winmain = 0;
    uint32_t found_render = 0;
    struct dirent *ent;
    while ((ent = readdir(dir)) != NULL) {
        if (ent->d_name[0] < '0' || ent->d_name[0] > '9') continue;
        char *endp = NULL;
        unsigned long tid_ul = strtoul(ent->d_name, &endp, 10);
        if (!endp || *endp != '\0' || tid_ul == 0 || tid_ul > 0xFFFFFFFFul) continue;

        char comm_path[128];
        int cn = snprintf(comm_path, sizeof(comm_path), "%s/%s/comm", task_dir, ent->d_name);
        if (cn <= 0 || (size_t)cn >= sizeof(comm_path)) continue;

        FILE *f = fopen(comm_path, "r");
        if (!f) continue;

        char comm[32];
        if (fgets(comm, sizeof(comm), f) != NULL) {
            strip_newline(comm);
            /* Match both exact "ACE: WinMain" and live build 27379955 "ACE: WinMain_Z " */
            if (strncmp(comm, STRATOS_COMM_WINMAIN, strlen(STRATOS_COMM_WINMAIN)) == 0) {
                if (found_winmain == 0 || (uint32_t)tid_ul == wine_pid) {
                    found_winmain = (uint32_t)tid_ul;
                }
            } else if (found_render == 0 &&
                       (strcmp(comm, STRATOS_COMM_RENDER_THR) == 0 ||
                        strncmp(comm, "ACE: Render", 11) == 0)) {
                found_render = (uint32_t)tid_ul;
            }
        }
        fclose(f);

        if (found_winmain != 0 && found_render != 0) break;
    }

    closedir(dir);

    if (out_winmain_tid) *out_winmain_tid = found_winmain;
    if (out_render_tid)  *out_render_tid = found_render;
    return (found_winmain != 0 || found_render != 0) ? 0 : -ENOENT;
}

int stratos_pin_tid_to_mask(uint32_t tid,
                            uint32_t cpu_mask,
                            uint32_t *out_actual_mask,
                            uint32_t *out_pinned) {
    if (out_actual_mask) *out_actual_mask = 0;
    if (out_pinned)      *out_pinned = 0;
    if (tid == 0 || cpu_mask == 0) return EINVAL;

    cpu_set_t req;
    CPU_ZERO(&req);
    for (int cpu = 0; cpu < 32; ++cpu) {
        if ((cpu_mask & (1u << cpu)) != 0) {
            CPU_SET(cpu, &req);
        }
    }

    if (sched_setaffinity((pid_t)tid, sizeof(req), &req) != 0) {
        return errno;
    }

    cpu_set_t actual;
    CPU_ZERO(&actual);
    if (sched_getaffinity((pid_t)tid, sizeof(actual), &actual) != 0) {
        return errno;
    }

    uint32_t actual_mask = cpuset_to_mask32(&actual);
    if (out_actual_mask) *out_actual_mask = actual_mask;
    if (out_pinned) *out_pinned = ((actual_mask & cpu_mask) != 0 && (actual_mask & ~cpu_mask) == 0) ? 1u : 0u;
    return 0;
}

int stratos_prime_pin_apply(XrInstance instance,
                            XrSession session,
                            uint32_t wine_pid,
                            uint32_t cpu_mask,
                            StratosPrimePinResult *out_result) {
    StratosPrimePinResult res;
    memset(&res, 0, sizeof(res));
    res.wine_pid = wine_pid;
    res.requested_cpu_mask = (cpu_mask != 0) ? cpu_mask : STRATOS_PRIME_CPU_MASK;

    int rc = stratos_find_msfs_tids(wine_pid, &res.winmain_tid, &res.render_tid);
    if (rc != 0) {
        LOGW("No MSFS threads found for pid=%u (rc=%d)", wine_pid, rc);
        if (out_result) *out_result = res;
        return rc;
    }

    PFN_xrSetAndroidApplicationThreadKHR pfnSetThread = NULL;
    if (instance != XR_NULL_HANDLE) {
        XrResult gipr = xrGetInstanceProcAddr(
                instance,
                "xrSetAndroidApplicationThreadKHR",
                (PFN_xrVoidFunction *)&pfnSetThread);
        if (XR_SUCCEEDED(gipr) && pfnSetThread != NULL) {
            res.resolved_xr_fn = 1u;
        } else {
            LOGW("xrSetAndroidApplicationThreadKHR unavailable (XrResult=%d)", (int)gipr);
        }
    }

    if (res.winmain_tid != 0) {
        if (res.resolved_xr_fn && session != XR_NULL_HANDLE) {
            XrResult r = pfnSetThread(
                    session,
                    XR_ANDROID_THREAD_TYPE_APPLICATION_MAIN_KHR,
                    res.winmain_tid);
            res.winmain_xr_result = (int32_t)r;
            if (!XR_SUCCEEDED(r)) {
                LOGW("xrSetAndroidApplicationThreadKHR(MAIN, tid=%u) failed: %d",
                     res.winmain_tid, (int)r);
            }
        }
        res.winmain_affinity_errno = (int32_t)stratos_pin_tid_to_mask(
                res.winmain_tid,
                res.requested_cpu_mask,
                &res.winmain_actual_mask,
                &res.winmain_pinned);
        /* If cross-process /top-app cpuset (0-5) blocks Prime mask 0xc0 (EINVAL),
         * pin WinMain to dedicated top Perf core CPU 5 (0x20) to stop 74.7% migration,
         * while keeping winmain_pinned=0 so telemetry truthfully reflects Prime status. */
        if (res.winmain_affinity_errno == EINVAL && res.requested_cpu_mask == STRATOS_PRIME_CPU_MASK) {
            uint32_t fb_pinned = 0;
            (void)stratos_pin_tid_to_mask(res.winmain_tid, (1u << 5), &res.winmain_actual_mask, &fb_pinned);
        }
        LOGI("WinMain tid=%u xr_resolved=%u xr=%d aff_errno=%d actual_mask=0x%x pinned=%u",
             res.winmain_tid, res.resolved_xr_fn, res.winmain_xr_result,
             res.winmain_affinity_errno, res.winmain_actual_mask, res.winmain_pinned);
    }

    if (res.render_tid != 0) {
        if (res.resolved_xr_fn && session != XR_NULL_HANDLE) {
            XrResult r = pfnSetThread(
                    session,
                    XR_ANDROID_THREAD_TYPE_RENDERER_MAIN_KHR,
                    res.render_tid);
            res.render_xr_result = (int32_t)r;
            if (!XR_SUCCEEDED(r)) {
                LOGW("xrSetAndroidApplicationThreadKHR(RENDERER, tid=%u) failed: %d",
                     res.render_tid, (int)r);
            }
        }
        res.render_affinity_errno = (int32_t)stratos_pin_tid_to_mask(
                res.render_tid,
                res.requested_cpu_mask,
                &res.render_actual_mask,
                &res.render_pinned);
        if (res.render_affinity_errno == EINVAL && res.requested_cpu_mask == STRATOS_PRIME_CPU_MASK) {
            uint32_t fb_pinned = 0;
            (void)stratos_pin_tid_to_mask(res.render_tid, (1u << 4), &res.render_actual_mask, &fb_pinned);
        }
        LOGI("RenderThr tid=%u xr_resolved=%u xr=%d aff_errno=%d actual_mask=0x%x pinned=%u",
             res.render_tid, res.resolved_xr_fn, res.render_xr_result,
             res.render_affinity_errno, res.render_actual_mask, res.render_pinned);
    }

    if (out_result) *out_result = res;

    int ok_main = (res.winmain_tid != 0 && res.winmain_pinned &&
                   res.resolved_xr_fn == 1u && session != XR_NULL_HANDLE &&
                   XR_SUCCEEDED(res.winmain_xr_result));
    int ok_rend = (res.render_tid != 0 && res.render_pinned &&
                   res.resolved_xr_fn == 1u && session != XR_NULL_HANDLE &&
                   XR_SUCCEEDED(res.render_xr_result));
    return (ok_main && ok_rend) ? 0 : -1;
}

#ifdef __ANDROID__
#include <unistd.h>

/* Probe only the verified game leader. Never narrow its affinity manually:
 * workers created during startup inherit their parent's CPU mask. */
void stratos_boot_prime_probe(XrInstance instance, XrSession session) {
    const char *request = "/data/data/com.winlator.cmod/files/stratos-boot-prime";
    FILE *f = fopen(request, "r");
    if (!f) return;
    unsigned int pid = 0;
    int parsed = fscanf(f, "%u", &pid);
    fclose(f);
    if (parsed != 1 || pid == 0 || pid > INT32_MAX) return;

    char path[64], exe[512];
    snprintf(path, sizeof(path), "/proc/%u/cmdline", pid);
    f = fopen(path, "rb");
    if (!f) return;
    size_t n = fread(exe, 1, sizeof(exe), f);
    fclose(f);
    if (!memchr(exe, 0, n)) return;
    const char *base = strrchr(exe, '\\');
    if (!base || strcmp(base + 1, "FlightSimulator2024.exe") != 0) return;
    if (unlink(request) != 0) return;

    PFN_xrSetAndroidApplicationThreadKHR set_thread = NULL;
    XrResult result = xrGetInstanceProcAddr(instance, "xrSetAndroidApplicationThreadKHR",
                                           (PFN_xrVoidFunction *)&set_thread);
    if (XR_FAILED(result) || !set_thread) {
        LOGW("boot probe unavailable result=%d", (int)result);
        return;
    }
    cpu_set_t mask;
    int before = sched_getaffinity((pid_t)pid, sizeof(mask), &mask) ? -1 : (int)cpuset_to_mask32(&mask);
    result = set_thread(session, XR_ANDROID_THREAD_TYPE_APPLICATION_MAIN_KHR, pid);
    int after = sched_getaffinity((pid_t)pid, sizeof(mask), &mask) ? -1 : (int)cpuset_to_mask32(&mask);
    LOGI("boot probe pid=%u xr=%d before=%d after=%d", pid, (int)result, before, after);
}
#endif
