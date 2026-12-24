#pragma once

#include <stdint.h>

#ifdef __ANDROID__
#include <jni.h>
#else
/* Host unit-test stub for openxr_platform.h Android prototypes */
typedef void *jobject;
#endif
#define XR_USE_PLATFORM_ANDROID 1
#include <openxr/openxr.h>
#include <openxr/openxr_platform.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Linux TASK_COMM_LEN is 16 bytes (15 chars + NUL). */
#define STRATOS_COMM_WINMAIN    "ACE: WinMain"
#define STRATOS_COMM_RENDER_THR "ACE: Render Thr"

/* Default Oryon Gen3 Prime core bitmask: CPU 6 and CPU 7. */
#define STRATOS_PRIME_CPU_MASK  ((1u << 6) | (1u << 7))

typedef struct StratosPrimePinResult {
    uint32_t wine_pid;
    uint32_t winmain_tid;
    uint32_t render_tid;
    uint32_t requested_cpu_mask;
    uint32_t winmain_actual_mask;
    uint32_t render_actual_mask;
    int32_t  winmain_xr_result;       /* XrResult or 0 if not attempted */
    int32_t  render_xr_result;        /* XrResult or 0 if not attempted */
    int32_t  winmain_affinity_errno;  /* 0 on success, else errno */
    int32_t  render_affinity_errno;   /* 0 on success, else errno */
    uint32_t winmain_pinned;          /* 1 if affinity strictly matches requested_cpu_mask */
    uint32_t render_pinned;           /* 1 if affinity strictly matches requested_cpu_mask */
    uint32_t resolved_xr_fn;          /* 1 if xrSetAndroidApplicationThreadKHR resolved */
    uint32_t reserved;
} StratosPrimePinResult;

#ifdef __ANDROID__
/* Consume one optional startup request from the Direct launcher. */
void stratos_boot_prime_probe(XrInstance instance, XrSession session);
#endif

/*
 * Scan /proc/<pid>/cmdline for a process running FlightSimulator2024.exe.
 * Returns the Linux PID on success, or 0 if not found.
 */
uint32_t stratos_find_wine_msfs_pid(void);

/*
 * Discover Wine's "ACE: WinMain" and "ACE: Render Thr" Linux TIDs under
 * /proc/<wine_pid>/task/<tid>/comm. Returns 0 if at least one thread was found,
 * or -errno if /proc/<wine_pid>/task could not be opened / neither matched.
 */
int stratos_find_msfs_tids(uint32_t wine_pid,
                           uint32_t *out_winmain_tid,
                           uint32_t *out_render_tid);

/*
 * Pin a single Linux TID to the CPU bitmask via sched_setaffinity() and verify
 * with sched_getaffinity() that the effective mask contains at least one
 * requested core and no stray non-requested cores (catches cpuset exclusions
 * such as /dev/cpuset/top-app/cpus = 0-5).
 * Returns 0 on success, or positive errno on failure.
 */
int stratos_pin_tid_to_mask(uint32_t tid,
                            uint32_t cpu_mask,
                            uint32_t *out_actual_mask,
                            uint32_t *out_pinned);

/*
 * Resolve xrSetAndroidApplicationThreadKHR on the active XrInstance, register
 * MSFS 2024's "ACE: WinMain" as XR_ANDROID_THREAD_TYPE_APPLICATION_MAIN_KHR and
 * "ACE: Render Thr" as XR_ANDROID_THREAD_TYPE_RENDERER_MAIN_KHR on `session`,
 * and pin both TIDs to `cpu_mask` (defaults to STRATOS_PRIME_CPU_MASK = CPU 6-7
 * when 0 is passed).
 *
 * Returns 0 ONLY if:
 *   1. Both WinMain and RenderThr TIDs were discovered;
 *   2. Both TIDs are strictly pinned to cpu_mask; and
 *   3. xrSetAndroidApplicationThreadKHR resolved (resolved_xr_fn == 1) and
 *      returned XR_SUCCEEDED for both threads.
 * Otherwise returns a negative status code with per-field diagnostics populated
 * in `out_result` (if non-NULL).
 */
int stratos_prime_pin_apply(XrInstance instance,
                            XrSession session,
                            uint32_t wine_pid,
                            uint32_t cpu_mask,
                            StratosPrimePinResult *out_result);

#ifdef __cplusplus
}
#endif
