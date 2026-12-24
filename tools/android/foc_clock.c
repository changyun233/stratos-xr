/* SPDX-License-Identifier: MIT */
#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static int64_t timespec_ns(const struct timespec *value)
{
    return (int64_t)value->tv_sec * 1000000000 + value->tv_nsec;
}

static int64_t timeval_ns(const struct timeval *value)
{
    return (int64_t)value->tv_sec * 1000000000 + (int64_t)value->tv_usec * 1000;
}

int main(int argc, char **argv)
{
    if (argc < 2 || argv[1][0] != '/') {
        fprintf(stderr, "Usage: foc-clock <absolute executable> [arguments]\n");
        return 2;
    }

    struct timespec start, end;
    if (clock_gettime(CLOCK_MONOTONIC, &start) == -1) {
        perror("foc-clock start");
        return 125;
    }

    pid_t child = fork();
    if (child == -1) {
        perror("foc-clock fork");
        return 125;
    }
    if (child == 0) {
        execv(argv[1], argv + 1);
        perror("foc-clock exec");
        _exit(127);
    }

    int status;
    struct rusage usage;
    pid_t waited;
    do {
        waited = wait4(child, &status, 0, &usage);
    } while (waited == -1 && errno == EINTR);
    if (waited == -1) {
        perror("foc-clock wait4");
        return 125;
    }
    if (clock_gettime(CLOCK_MONOTONIC, &end) == -1) {
        perror("foc-clock end");
        return 125;
    }

    int64_t elapsed = timespec_ns(&end) - timespec_ns(&start);
    if (elapsed <= 0) {
        fprintf(stderr, "foc-clock: nonpositive monotonic interval\n");
        return 125;
    }
    if (!WIFEXITED(status)) {
        fprintf(stderr, "foc-clock: client terminated without a normal exit\n");
        return WIFSIGNALED(status) ? 128 + WTERMSIG(status) : 125;
    }

    int exit_code = WEXITSTATUS(status);
    fprintf(stderr, "\nFOC_NATIVE_TIME=%d,%" PRId64 ",%" PRId64 ",%" PRId64 ",%ld,%ld,%ld\n",
            exit_code, elapsed, timeval_ns(&usage.ru_utime), timeval_ns(&usage.ru_stime),
            usage.ru_maxrss, usage.ru_minflt, usage.ru_majflt);
    return exit_code;
}
