#include "rpmalloc.h"

#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/mman.h>
#include <unistd.h>

enum {
    MIB = 1024 * 1024,
    BLOCK_BYTES = 512 * 1024,
    BLOCK_COUNT = 384,
};

static void *blocks[BLOCK_COUNT];
static size_t page_bytes;
static size_t succeeded_bytes;
static int fail_next;

int __real_madvise(void *, size_t, int);

int __wrap_madvise(void *addr, size_t size, int advise)
{
    if (advise == MADV_DONTNEED && fail_next)
    {
        fail_next = 0;
        errno = EINVAL;
        return -1;
    }
    int result = __real_madvise(addr, size, advise);
    if (result == 0 && advise == MADV_DONTNEED)
        succeeded_bytes += size;
    return result;
}

static void check_empty_collection(void)
{
    rpmalloc_collect_stats_t stats;
    rpmalloc_thread_collect_stats(&stats);
    assert(stats.blocks == 0 && stats.attempted_bytes == 0 &&
           stats.succeeded_bytes == 0 && stats.failed_bytes == 0);
}

static void *free_from_worker(void *unused)
{
    (void)unused;
    for (size_t i = 0; i < BLOCK_COUNT; ++i)
        rpfree(blocks[i]);
    rpmalloc_thread_initialize();
    check_empty_collection();
    rpmalloc_thread_finalize();
    return NULL;
}

int main(void)
{
    page_bytes = (size_t)sysconf(_SC_PAGESIZE);
    assert(page_bytes != (size_t)-1 && page_bytes != 0);
    rpmalloc_config_t config = {.page_size = page_bytes, .unmap_on_finalize = 1};
    assert(rpmalloc_initialize_config(NULL, &config) == 0);

    for (size_t i = 0; i < BLOCK_COUNT; ++i)
    {
        volatile unsigned char *block = rpmalloc(BLOCK_BYTES);
        assert(block);
        for (size_t j = 0; j < BLOCK_BYTES; j += page_bytes)
            block[j] = 1;
        blocks[i] = (void *)block;
    }
    volatile unsigned char *live = rpmalloc(BLOCK_BYTES);
    assert(live);
    for (size_t j = 0; j < BLOCK_BYTES; j += page_bytes)
        live[j] = 7;

    pthread_t worker;
    assert(pthread_create(&worker, NULL, free_from_worker, NULL) == 0);
    assert(pthread_join(worker, NULL) == 0);
    assert(succeeded_bytes == 0);
    rpmalloc_thread_collect();
    assert(succeeded_bytes == 0);

    rpmalloc_collect_stats_t stats;
    fail_next = TEST_DECOMMIT_FAILURE;
    rpmalloc_thread_collect_stats(&stats);
    assert(!fail_next);
    assert(stats.blocks == BLOCK_COUNT - 3);
    assert(stats.succeeded_bytes == 3 * (64 * MIB - page_bytes));
    assert(stats.succeeded_bytes == succeeded_bytes);
    assert(stats.failed_bytes == TEST_DECOMMIT_FAILURE * (64 * MIB - page_bytes));
    assert(stats.attempted_bytes == stats.succeeded_bytes + stats.failed_bytes);
    check_empty_collection();

    volatile unsigned char *reused = rpcalloc(1, 448 * 1024);
    assert(reused);
    for (size_t j = 0; j < 448 * 1024; j += page_bytes)
    {
        assert(reused[j] == 0);
        reused[j] = 3;
    }
    for (size_t j = 0; j < BLOCK_BYTES; j += page_bytes)
        assert(live[j] == 7);
    rpfree((void *)reused);
    rpfree((void *)live);
    rpmalloc_finalize();
    printf("blocks=%zu decommitted_B=%zu failed_B=%zu\n",
           stats.blocks, stats.succeeded_bytes, stats.failed_bytes);
}
