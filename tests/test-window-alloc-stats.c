#include <assert.h>
#include <string.h>

#define window_pace window_pace_reference
#define window_pace_reserve window_pace_reference_reserve
#include "pace-reference.h"
#undef window_pace_reserve
#undef window_pace
#undef VKD3D_WINDOW_PACE_H
#include "window_pace.h"
#include "window_alloc_stats.h"

static void test_pace_reserve(void)
{
    const uint64_t mib = 1024 * 1024;
    unsigned int step, pattern;

    for (pattern = 0; pattern != 6; ++pattern)
    {
        struct window_pace_reference baseline = {0};
        struct window_pace candidate = {0};
        uint64_t now_ns = 0;

        for (step = 0; step != 1024; ++step)
        {
            const uint64_t size = ((step * (pattern + 7u)) & 63u) * mib;
            uint32_t expected, actual;

            if (pattern & 1u)
                now_ns += 900000ull * (step % 173u);
            expected = window_pace_reference_reserve(&baseline, now_ns, size);
            actual = window_pace_reserve(&candidate, now_ns, size);
            assert(expected == actual);
            assert(baseline.bytes == candidate.bytes && baseline.last_ns == candidate.last_ns);
            assert(baseline.debt_ns == candidate.debt_ns && baseline.spent_ms == candidate.spent_ms);
            assert(window_pace_exhausted(&candidate) ==
                    (baseline.bytes >= 2048 * mib || baseline.spent_ms >= 20000));
        }
        assert(window_pace_exhausted(&candidate));
    }
}

static void print_row(const struct window_alloc_counters *counters, uint64_t timestamp_ns, uint64_t sample, bool final)
{
    char row[768];
    size_t length = window_alloc_csv_row(row, sizeof(row), counters, timestamp_ns, sample, final, true);

    assert(length && strlen(row) == length);
    assert(row[length - 1] == '\n');
    fputs(row, stdout);
}

int main(void)
{
    VkBaseInStructure host = {VK_STRUCTURE_TYPE_IMPORT_MEMORY_HOST_POINTER_INFO_EXT, NULL};
    VkBaseInStructure win32 = {VK_STRUCTURE_TYPE_IMPORT_MEMORY_WIN32_HANDLE_INFO_KHR, NULL};
    VkBaseInStructure export_info = {VK_STRUCTURE_TYPE_EXPORT_MEMORY_ALLOCATE_INFO, NULL};
    VkBaseInStructure flags = {VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_FLAGS_INFO, &host};
    struct window_alloc_counters counters = {0};
    char tiny[8];

    test_pace_reserve();
    assert(window_alloc_classify(NULL, false) == WINDOW_ALLOC_ORDINARY);
    assert(window_alloc_classify(&export_info, false) == WINDOW_ALLOC_ORDINARY);
    assert(window_alloc_classify(&export_info, true) == WINDOW_ALLOC_CHUNK);
    assert(window_alloc_classify(&flags, false) == WINDOW_ALLOC_IMPORT);
    flags.pNext = &win32;
    assert(window_alloc_classify(&flags, false) == WINDOW_ALLOC_IMPORT);
    flags.pNext = &export_info;
    assert(window_alloc_classify(&flags, false) == WINDOW_ALLOC_ORDINARY);
    assert(!window_alloc_csv_row(tiny, sizeof(tiny), &counters, 1, 1, false, false));
    fputs(window_alloc_csv_header, stdout);

    /* Real driver backing memory only. Suballocation activity does not call add/remove. */
    window_alloc_add(&counters, WINDOW_ALLOC_ORDINARY, UINT64_C(5000000000));
    window_alloc_add(&counters, WINDOW_ALLOC_CHUNK, 67108864);
    window_alloc_pace_begin(&counters, 100, false);
    window_alloc_pace_begin(&counters, 200, true);
    assert(counters.live_bytes == UINT64_C(5067108864));
    assert(counters.peak_bytes == counters.live_bytes);
    print_row(&counters, 1000000000, 1, false);

    window_alloc_remove(&counters, WINDOW_ALLOC_ORDINARY, UINT64_C(5000000000));
    window_alloc_add(&counters, WINDOW_ALLOC_IMPORT, 8589934592);
    window_alloc_pace_end(&counters, 200, 1500000000);
    window_alloc_pace_end(&counters, 100, 1300000000);
    assert(counters.last_finish_ns == 1500000000);
    assert(counters.waits_started == 2 && counters.waits_finished == 2);
    assert(counters.kind[WINDOW_ALLOC_IMPORT].allocations == 1);
    assert(counters.live_bytes == UINT64_C(8657043456));
    assert(counters.peak_bytes == counters.live_bytes);
    print_row(&counters, 2000000000, 2, false);

    window_alloc_remove(&counters, WINDOW_ALLOC_IMPORT, 8589934592);
    window_alloc_remove(&counters, WINDOW_ALLOC_CHUNK, 67108864);
    window_alloc_remove(&counters, WINDOW_ALLOC_CHUNK, 67108864);
    assert(!counters.live_bytes && counters.unmatched_frees == 1);
    assert(counters.peak_bytes == UINT64_C(8657043456));
    print_row(&counters, 2100000000, 3, true);
}
