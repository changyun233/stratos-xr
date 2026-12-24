/* Differential fixture for the Wine virtual.c protection update. */
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

typedef uint8_t BYTE;
typedef int BOOL;
typedef uintptr_t UINT_PTR;
typedef size_t SIZE_T;
typedef uint32_t ULONG;
typedef uint32_t DWORD;
typedef int32_t NTSTATUS;

#define _WIN64
#define FALSE 0
#define TRUE 1
#define TRACE(...) ((void)0)
#define ROUND_ADDR(addr,mask) ((void *)((UINT_PTR)(addr) & ~(UINT_PTR)(mask)))
#define ROUND_SIZE(addr,size,mask) (((SIZE_T)(size) + ((UINT_PTR)(addr) & (mask)) + (mask)) & ~(UINT_PTR)(mask))
#define VPROT_READ       0x01
#define VPROT_WRITE      0x02
#define VPROT_EXEC       0x04
#define VPROT_WRITECOPY  0x08
#define VPROT_GUARD      0x10
#define VPROT_COMMITTED  0x20
#define VPROT_WRITEWATCH 0x40
#define VPROT_COPIED     0x80
#define PAGE_NOACCESS          0x01
#define PAGE_READONLY          0x02
#define PAGE_READWRITE         0x04
#define PAGE_WRITECOPY         0x08
#define PAGE_EXECUTE           0x10
#define PAGE_EXECUTE_READ      0x20
#define PAGE_EXECUTE_READWRITE 0x40
#define PAGE_EXECUTE_WRITECOPY 0x80
#define PAGE_GUARD            0x100
#define SEC_FILE               0x00800000u
#define SEC_IMAGE              0x01000000u
#define SEC_RESERVE            0x04000000u
#define SEC_COMMIT             0x08000000u
#define STATUS_SUCCESS                 ((NTSTATUS)0x00000000)
#define STATUS_ACCESS_DENIED           ((NTSTATUS)0xc0000022)
#define STATUS_INVALID_PAGE_PROTECTION ((NTSTATUS)0xc0000045)

struct file_view { unsigned int protect; };

enum { PAGE = 4096, PAGE_COUNT = 80, ARENA_SIZE = PAGE * PAGE_COUNT, HOST_16K = 4 * PAGE };
static const unsigned int page_shift = 12;
static const UINT_PTR page_size = PAGE, page_mask = PAGE - 1;
static const size_t pages_vprot_shift = 20, pages_vprot_mask = (1u << 20) - 1;
static size_t pages_vprot_size;
static BYTE **pages_vprot;
static BYTE *arena;
static UINT_PTR host_page_size, host_page_mask;
static int use_kernel_writewatch, enable_write_exceptions, force_exec_prot;
static unsigned int page_reads, conversions;

struct operation
{
    size_t start, length;
    int prot;
    BYTE table[PAGE_COUNT];
};

struct outcome
{
    struct operation operations[PAGE_COUNT * 2];
    unsigned int count, reads, converted;
    int status, saved_errno;
    BYTE table[PAGE_COUNT];
};

static struct outcome *outcome;
static uint64_t fail_attempts;
static bool real_mprotect;

static BYTE *table_byte(unsigned int page)
{
    size_t idx = ((UINT_PTR)arena >> page_shift) + page;
    return pages_vprot[idx >> pages_vprot_shift] + (idx & pages_vprot_mask);
}

static void snapshot(BYTE table[PAGE_COUNT])
{
    for (unsigned int page = 0; page < PAGE_COUNT; ++page)
        table[page] = *table_byte(page);
}

static int observe_mprotect(void *addr, size_t len, int prot)
{
    assert(outcome->count < PAGE_COUNT * 2);
    assert((BYTE *)addr >= arena && (BYTE *)addr + len <= arena + ARENA_SIZE);
    const unsigned int attempt = outcome->count++;
    struct operation *call = &outcome->operations[attempt];
    call->start = (BYTE *)addr - arena;
    call->length = len;
    call->prot = prot;
    snapshot(call->table);
    if (attempt < 64 && (fail_attempts & (UINT64_C(1) << attempt)))
    {
        errno = attempt ? EINVAL : EACCES;
        return -1;
    }
    return real_mprotect ? mprotect(addr, len, prot) : 0;
}

#define mprotect observe_mprotect
#include "original.inc"
#include "candidate.inc"
#undef mprotect

enum { KERNEL_WATCH = 1, VIEW_WATCH = 2, WRITE_EXCEPTIONS = 4, FORCE_EXEC = 8 };

struct scenario
{
    size_t host, start, length;
    unsigned int settings, flags;
    uint64_t fail;
    bool use_ntstatus, use_kernel, uniform_neighbours;
};

static void run(const struct scenario *test, bool candidate, struct outcome *result)
{
    host_page_size = test->host;
    host_page_mask = host_page_size - 1;
    use_kernel_writewatch = !!(test->settings & KERNEL_WATCH);
    enable_write_exceptions = !!(test->settings & WRITE_EXCEPTIONS);
    force_exec_prot = !!(test->settings & FORCE_EXEC);
    const BYTE seeded = VPROT_READ | VPROT_WRITE | VPROT_COMMITTED;
    for (unsigned int page = 0; page < PAGE_COUNT; ++page)
        *table_byte(page) = seeded | (!test->uniform_neighbours && page % 2 ? VPROT_WRITEWATCH : 0);

    struct file_view view = {.protect = (test->settings & VIEW_WATCH) ? VPROT_WRITEWATCH : 0};
    BYTE *base = arena + test->start;
    outcome = result;
    result->count = 0;
    conversions = page_reads = 0;
    real_mprotect = test->use_kernel;
    fail_attempts = test->fail;
    errno = ENOMSG;

    if (test->use_ntstatus)
        result->status = (candidate ? candidate_set_protection : original_set_protection)(
            &view, base, test->length, test->flags);
    else
        result->status = (candidate ? candidate_set_vprot : original_set_vprot)(
            &view, base, test->length, (BYTE)test->flags);

    result->saved_errno = errno;
    result->reads = page_reads;
    result->converted = conversions;
    snapshot(result->table);
    if (test->use_kernel) assert(!mprotect(arena, ARENA_SIZE, PROT_NONE));
}

static unsigned int comparisons;
static struct outcome original, candidate;

static void compare(const struct scenario *test)
{
    run(test, false, &original);
    run(test, true, &candidate);
    if (original.status != candidate.status || original.saved_errno != candidate.saved_errno ||
        original.count != candidate.count || memcmp(original.table, candidate.table, PAGE_COUNT))
    {
        fprintf(stderr, "result mismatch: host=%zu offset=%zu length=%zu settings=%u flags=%#x failure=%llu\n",
                test->host, test->start, test->length, test->settings, test->flags,
                (unsigned long long)test->fail);
        abort();
    }
    for (unsigned int i = 0; i < original.count; ++i)
    {
        const struct operation *a = &original.operations[i], *b = &candidate.operations[i];
        assert(a->start == b->start && a->length == b->length && a->prot == b->prot);
        assert(!memcmp(a->table, b->table, PAGE_COUNT));
    }
    ++comparisons;
}

static void fixtures(void)
{
    static const struct { size_t start, length; } shapes[] = {
        {12 * PAGE, 8 * PAGE}, {16 * PAGE, 4 * PAGE}, {13 * PAGE, PAGE},
        {12 * PAGE, 0}, {13 * PAGE + 1, 3 * PAGE}, {13 * PAGE, 4 * PAGE - 1},
    };
    for (size_t host = PAGE; host <= HOST_16K; host *= 4)
        for (unsigned int settings = 0; settings < 16; ++settings)
            for (unsigned int vprot = 0; vprot <= UINT8_MAX; ++vprot)
                for (size_t shape = 0; shape < sizeof(shapes) / sizeof(shapes[0]); ++shape)
                {
                    const struct scenario test = {host, shapes[shape].start, shapes[shape].length,
                                                  settings, vprot, 0, false, false, false};
                    compare(&test);
                    const bool watched = (settings & VIEW_WATCH) || (vprot & VPROT_WRITEWATCH) ||
                        ((settings & WRITE_EXCEPTIONS) && (vprot & VPROT_EXEC) &&
                         (vprot & (VPROT_WRITE | VPROT_WRITECOPY)));
                    if (host == PAGE && shape < 2 && !watched)
                    {
                        assert(original.reads == test.length / PAGE && original.converted == original.reads);
                        assert(candidate.reads == 0 && candidate.converted == 1);
                    }
                    else assert(original.reads == candidate.reads && original.converted == candidate.converted);
                }

    struct scenario example = {HOST_16K, 13 * PAGE, 2 * PAGE, 0,
                               VPROT_COMMITTED | VPROT_READ, 0, false, false, true};
    compare(&example);
    assert(candidate.count == 1 && candidate.operations[0].start == 12 * PAGE);
    assert(candidate.operations[0].length == HOST_16K && candidate.operations[0].prot == (PROT_READ | PROT_WRITE));

    example = (struct scenario){PAGE, 12 * PAGE, 8 * PAGE, FORCE_EXEC, PAGE_READWRITE, 1, true, false, false};
    compare(&example);
    assert(candidate.count == 2 && candidate.status == STATUS_SUCCESS && candidate.saved_errno == EACCES);
    assert(candidate.operations[0].prot == (PROT_READ | PROT_WRITE | PROT_EXEC));
    assert(candidate.operations[1].prot == (PROT_READ | PROT_WRITE));
    example.fail = 3;
    compare(&example);
    assert(candidate.count == 2 && candidate.status == STATUS_ACCESS_DENIED && candidate.saved_errno == EINVAL);
    example.flags = PAGE_READONLY;
    compare(&example);
    assert(candidate.count == 1 && candidate.status == STATUS_ACCESS_DENIED && candidate.saved_errno == EACCES);
    example.flags = PAGE_WRITECOPY;
    compare(&example);
    assert(candidate.count == 0 && candidate.status == STATUS_INVALID_PAGE_PROTECTION);

    example = (struct scenario){PAGE, 12 * PAGE, 8 * PAGE, VIEW_WATCH,
                               VPROT_READ | VPROT_WRITE | VPROT_COMMITTED, 2, false, false, false};
    compare(&example);
    assert(candidate.count == 2 && !candidate.status && candidate.saved_errno == EINVAL);

    example = (struct scenario){PAGE, PAGE, 64 * PAGE, 0, PAGE_READONLY, 0, true, false, false};
    if (sysconf(_SC_PAGESIZE) == PAGE) example.use_kernel = true;
    compare(&example);
    assert(candidate.status == STATUS_SUCCESS && candidate.count == 1);
    assert(original.reads == 64 && original.converted == 64 && candidate.reads == 0 && candidate.converted == 1);
    printf("64-page range: page reads %u -> %u, conversions %u -> %u, one mprotect%s\n",
           original.reads, candidate.reads, original.converted, candidate.converted,
           example.use_kernel ? " (real Linux syscall)" : " (recorded)");
}

#ifdef TIME_VPROT
#include <time.h>
#include "timed_original.inc"
#include "timed_candidate.inc"

static uint64_t cpu_ns(void)
{
    struct timespec t;
    assert(!clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t));
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

/* Real mprotect, no observation hooks or synthetic failure injection. */
static void benchmark(void)
{
    const unsigned int iterations = 10000;
    struct file_view view = {0};
    if (sysconf(_SC_PAGESIZE) != PAGE) return;
    host_page_size = PAGE;
    host_page_mask = PAGE - 1;
    use_kernel_writewatch = enable_write_exceptions = force_exec_prot = 0;
    for (unsigned int pages = 1; pages <= 64; pages *= 8)
    {
        for (unsigned int round = 0; round < 10; round++)
        {
            bool fast = (round % 4 == 1 || round % 4 == 2);
            NTSTATUS (*update)(struct file_view *, void *, SIZE_T, ULONG) =
                fast ? timed_candidate_set_protection : timed_original_set_protection;
            uint64_t start = cpu_ns();
            for (unsigned int i = 0; i < iterations; i++)
                assert(update(&view, arena + PAGE, pages * PAGE,
                              i % 2 ? PAGE_READONLY : PAGE_READWRITE) == STATUS_SUCCESS);
            uint64_t elapsed = cpu_ns() - start;
            if (round >= 2)
                printf("pages=%u fast=%d ns_per_call=%llu\n", pages, fast,
                       (unsigned long long)(elapsed / iterations));
        }
    }
}
#endif

int main(void)
{
    const size_t length = ARENA_SIZE + HOST_16K;
    const UINT_PTR hint = (UINT64_C(1) << (pages_vprot_shift + page_shift)) - 16 * PAGE;
    BYTE *mapping = mmap((void *)hint, length, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    assert(mapping != MAP_FAILED);
    arena = (BYTE *)(((UINT_PTR)mapping + HOST_16K - 1) & ~(UINT_PTR)(HOST_16K - 1));
    const size_t directory_shift = page_shift + pages_vprot_shift;
    const size_t first = (UINT_PTR)arena >> directory_shift;
    pages_vprot_size = ((UINT_PTR)(arena + ARENA_SIZE) >> directory_shift) + 1;
    pages_vprot = calloc(pages_vprot_size, sizeof(*pages_vprot));
    assert(pages_vprot);
    for (size_t index = first; index < pages_vprot_size; ++index)
    {
        pages_vprot[index] = calloc(pages_vprot_mask + 1, sizeof(BYTE));
        assert(pages_vprot[index]);
    }
    fixtures();
#ifdef TIME_VPROT
    benchmark();
#endif
    printf("%u original/candidate comparisons; %zu page-table directories exercised\n",
           comparisons, pages_vprot_size - first);
    for (size_t index = first; index < pages_vprot_size; ++index) free(pages_vprot[index]);
    free(pages_vprot);
    assert(!munmap(mapping, length));
    return 0;
}
