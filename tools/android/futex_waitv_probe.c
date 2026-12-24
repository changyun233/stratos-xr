// Standalone kernel smoke test. Shell success does not test app seccomp.
#define _GNU_SOURCE
#include <errno.h>
#include <linux/futex.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifdef STRATOS_APP_PROBE
#include <android/log.h>
#include <android/native_activity.h>
#include <sys/prctl.h>
#define REPORT(...) __android_log_print(ANDROID_LOG_INFO, "StratosWaitv", __VA_ARGS__)
#else
#define REPORT(...) printf(__VA_ARGS__)
#endif

static int probe(void) {
    uint32_t *words = mmap(NULL, 4096, PROT_READ | PROT_WRITE,
                           MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (words == MAP_FAILED) return 1;
    struct futex_waitv vec[2] = {
        {.uaddr = (uintptr_t)&words[0], .flags = FUTEX_32},
        {.uaddr = (uintptr_t)&words[1], .flags = FUTEX_32},
    };
    struct timespec until;
    if (clock_gettime(CLOCK_MONOTONIC, &until)) return 1;
    until.tv_sec += 2;
    pid_t child = fork();
    if (child < 0) return 1;
    if (!child) {
        long index = syscall(__NR_futex_waitv, vec, 2, 0, &until, CLOCK_MONOTONIC);
        int error = index < 0 ? errno : 0;
        // No stdio or allocation after fork in the app process.
        _exit(index == 1 ? 0 : (error > 0 && error < 255 ? error : 255));
    }
    long woke = 0;
    for (int i = 0; i < 1000 && !woke; ++i) {
        usleep(1000);
        woke = syscall(__NR_futex, &words[1], FUTEX_WAKE, 1, NULL, NULL, 0);
    }
    int status;
    if (waitpid(child, &status, 0) != child) return 1;
    REPORT("wait_index=%d wake_count=%ld child_signal=%d child_status=%d\n",
           WIFEXITED(status) && !WEXITSTATUS(status) ? 1 : -1, woke,
           WIFSIGNALED(status) ? WTERMSIG(status) : 0, WIFEXITED(status) ? WEXITSTATUS(status) : -1);
    munmap(words, 4096);
    return !(woke == 1 && WIFEXITED(status) && WEXITSTATUS(status) == 0);
}

#ifdef STRATOS_APP_PROBE
void ANativeActivity_onCreate(ANativeActivity *activity, void *saved, size_t size) {
    int filter = prctl(PR_GET_SECCOMP, 0, 0, 0, 0);
    int result = probe();
    REPORT("seccomp=%d result=%d", filter, result);
    ANativeActivity_finish(activity);
}
#else
int main(void) { return probe(); }
#endif
