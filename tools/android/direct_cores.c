#define _GNU_SOURCE
#ifdef __ANDROID__
#include <android/log.h>
#endif
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <sched.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static volatile sig_atomic_t stopping;
static volatile sig_atomic_t child_changed;
static unsigned long changes, failures;
static size_t peak_game_threads;
static const char vr_log[] = "home/xuser-4/.wine/drive_c/stratos-xr/vr/stratos_xr.log";

static void report(const char *session, const char *event)
{
    const char *fmt = "%s %s game_threads=%zu changes=%lu failures=%lu";
#ifdef __ANDROID__
    __android_log_print(ANDROID_LOG_INFO, "StratosCores", fmt, session, event,
                        peak_game_threads, changes, failures);
#else
    fprintf(stderr, fmt, session, event, peak_game_threads, changes, failures);
    fputc('\n', stderr);
#endif
}

static void handle_signal(int sig)
{
    if (sig == SIGCHLD)
        child_changed = 1;
    else
        stopping = sig;
}

static pid_t numeric_id(const char *name)
{
    char *end;
    if (!isdigit((unsigned char)*name))
        return 0;
    long id = strtol(name, &end, 10);
    return !*end && id > 0 && id <= INT_MAX ? (pid_t)id : 0;
}

static ssize_t read_at(int dir, const char *name, char *buf, size_t len)
{
    int fd = openat(dir, name, O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return -1;
    ssize_t count = read(fd, buf, len - 1);
    close(fd);
    if (count >= 0)
        buf[count] = '\0';
    return count;
}

static bool starts(const char *value, const char *prefix)
{
    return strncmp(value, prefix, strlen(prefix)) == 0;
}

static bool has_session(int proc, const char *marker)
{
    int fd = openat(proc, "environ", O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return false;
    FILE *env = fdopen(fd, "r");
    if (!env) {
        close(fd);
        return false;
    }
    char *item = NULL;
    size_t cap = 0;
    bool found = false;
    ssize_t len;
    while ((len = getdelim(&item, &cap, '\0', env)) > 0) {
        if ((size_t)len == strlen(marker) + 1 && strcmp(item, marker) == 0) {
            found = true;
            break;
        }
    }
    free(item);
    fclose(env);
    return found;
}

static unsigned long cpu_freq(unsigned cpu, unsigned long fallback)
{
    char path[96], buf[32];
    snprintf(path, sizeof(path), "/sys/devices/system/cpu/cpu%u/cpufreq/scaling_max_freq", cpu);
    if (read_at(AT_FDCWD, path, buf, sizeof(buf)) <= 0)
        return fallback;
    unsigned long freq = strtoul(buf, NULL, 10);
    return freq ? freq : fallback;
}

static bool vr_started(const struct stat *baseline)
{
    struct stat now;
    return stat(vr_log, &now) == 0 && now.st_size > 0 &&
        (now.st_ino != baseline->st_ino || now.st_dev != baseline->st_dev ||
         now.st_size != baseline->st_size || now.st_mtim.tv_sec != baseline->st_mtim.tv_sec ||
         now.st_mtim.tv_nsec != baseline->st_mtim.tv_nsec);
}

static int apply_mask(pid_t tid, unsigned bits, int task)
{
    cpu_set_t want, current;
    CPU_ZERO(&want);
    for (unsigned cpu = 0; cpu < 8; cpu++) {
        if (bits & (1u << cpu))
            CPU_SET(cpu, &want);
    }
    if (sched_getaffinity(tid, sizeof(current), &current) != 0)
        return -1;
    if (CPU_EQUAL(&current, &want))
        return 0;
    // A procfs fd refers to the original task even if its numeric TID is reused.
    // Check that it is still alive immediately before the numeric-TID syscall.
    char stat_buf[8];
    if (task >= 0 && read_at(task, "stat", stat_buf, sizeof(stat_buf)) <= 0)
        return -1;
    return sched_setaffinity(tid, sizeof(want), &want) == 0 ? 1 : -1;
}

struct masks {
    unsigned early, work, render, background;
};

static size_t schedule_tasks(int proc, pid_t pid, bool game, bool vr, struct masks masks)
{
    int tasks = openat(proc, "task", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (tasks < 0)
        return 0;
    DIR *dir = fdopendir(tasks);
    if (!dir) {
        close(tasks);
        return 0;
    }
    struct dirent *entry;
    size_t count = 0;
    if (game) {
        while ((entry = readdir(dir)) != NULL)
            count += numeric_id(entry->d_name) != 0;
        rewinddir(dir);
    }
    while (!stopping && (entry = readdir(dir)) != NULL) {
        pid_t tid = numeric_id(entry->d_name);
        if (!tid)
            continue;
        int task = openat(tasks, entry->d_name, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        if (task < 0)
            continue;
        unsigned want = masks.background;
        if (game && tid == pid) {
            want = count > 6 ? masks.work : masks.early;
        } else if (game) {
            char comm[32];
            if (read_at(task, "comm", comm, sizeof(comm)) <= 0) {
                close(task);
                continue;
            }
            if (starts(comm, "ACE: Render"))
                want = vr ? masks.render : masks.background;
            else if (!starts(comm, "ACE: METhread") && !starts(comm, "AK::") &&
                     !starts(comm, "CodecLooper") && !starts(comm, "GLThread"))
                want = masks.work;
        }
        int outcome = apply_mask(tid, want, task);
        changes += outcome > 0;
        failures += outcome < 0;
        close(task);
    }
    closedir(dir);
    return count;
}

// Return 1 for the game, 2 for the legacy auxiliary allowlist.
static int process_role(int proc)
{
    char name[4096];
    ssize_t len = read_at(proc, "cmdline", name, sizeof(name));
    if (len <= 0 || !memchr(name, '\0', len))
        return 0;
    const char *base = name;
    for (const char *p = name; *p; p++) {
        if (*p == '/' || *p == '\\')
            base = p + 1;
    }
    if (strcmp(base, "FlightSimulator2024.exe") == 0 && strstr(name, "MSFS2024"))
        return 1;
    if (strcmp(base, "wineserver") == 0 || strcmp(base, "StratosLight.exe") == 0 ||
        strcmp(base, "dockhost.exe") == 0 || strcmp(base, "explorer.exe") == 0 ||
        strcmp(base, "winhandler.exe") == 0)
        return 2;
    return 0;
}

static size_t scan(const char *marker, const struct stat *baseline)
{
    DIR *dir = opendir("/proc");
    if (!dir)
        return 0;
    int root = dirfd(dir);
    struct dirent *entry;
    struct masks masks = cpu_freq(6, 1497600) < cpu_freq(5, 2745600) ?
        (struct masks){0x3f, 0x3f, 0x30, 0xc0} :
        (struct masks){0xc0, 0xfc, 0x60, 0x03};
    size_t count = 0;
    bool vr = vr_started(baseline);
    // Preserve startup behavior: apply auxiliary masks once the game appears.
    for (int wanted = 1; wanted <= 2; wanted++) {
        while (!stopping && (entry = readdir(dir)) != NULL) {
            pid_t pid = numeric_id(entry->d_name);
            if (!pid)
                continue;
            int proc = openat(root, entry->d_name, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
            if (proc < 0)
                continue;
            struct stat info;
            if (fstat(proc, &info) == 0 && info.st_uid == getuid() &&
                process_role(proc) == wanted && has_session(proc, marker)) {
                size_t threads = schedule_tasks(proc, pid, wanted == 1, vr, masks);
                if (threads > count)
                    count = threads;
            }
            close(proc);
        }
        if (!count)
            break;
        rewinddir(dir);
    }
    closedir(dir);
    return count;
}

int main(int argc, char **argv)
{
    if (argc < 3 || strlen(argv[1]) != 16 || strspn(argv[1], "0123456789abcdef") != 16) {
        fprintf(stderr, "Usage: direct-cores SESSION COMMAND [ARGS...]\n");
        return 2;
    }
    char marker[sizeof("STRATOS_ADB_RUN=") + 16];
    snprintf(marker, sizeof(marker), "STRATOS_ADB_RUN=%s", argv[1]);

    struct stat baseline = {0};
    stat(vr_log, &baseline);
    struct sigaction action = {.sa_handler = handle_signal, .sa_flags = SA_NOCLDSTOP};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGCHLD, &action, NULL) || sigaction(SIGHUP, &action, NULL) ||
        sigaction(SIGINT, &action, NULL) || sigaction(SIGTERM, &action, NULL))
        return 2;
    pid_t parent = getppid();
    if (prctl(PR_SET_PDEATHSIG, SIGTERM) || getppid() != parent || parent == 1)
        return 2;

    pid_t supervisor = getpid();
    pid_t child = fork();
    if (child < 0)
        return 2;
    if (!child) {
        action.sa_handler = SIG_DFL;
        sigaction(SIGHUP, &action, NULL);
        sigaction(SIGINT, &action, NULL);
        sigaction(SIGTERM, &action, NULL);
        if (prctl(PR_SET_PDEATHSIG, SIGTERM) || getppid() != supervisor ||
            apply_mask(0, 0x3f, -1) < 0)
            _exit(126);
        execvp(argv[2], &argv[2]);
        _exit(127);
    }
    report(argv[1], "start");
    int status;
    for (;;) {
        child_changed = 0;
        pid_t result = waitpid(child, &status, WNOHANG);
        if (result == child) {
            report(argv[1], "stop");
            return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
        }
        if (result < 0 && errno != EINTR)
            return 2;
        if (stopping) {
            kill(child, SIGTERM);
            report(argv[1], "interrupted");
            return 128 + stopping;
        }
        size_t threads = scan(marker, &baseline);
        if (threads > peak_game_threads) {
            bool first = peak_game_threads == 0;
            peak_game_threads = threads;
            if (first)
                report(argv[1], "matched");
        }
        if (!child_changed && !stopping) {
            struct timespec interval = threads > 12 ?
                (struct timespec){.tv_sec = 4} : (struct timespec){.tv_nsec = 500000000};
            nanosleep(&interval, NULL);
        }
    }
}
