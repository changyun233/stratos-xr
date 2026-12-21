#!/usr/bin/env bash
# Compare the exact 2816 MiB baseline and tail variant without a Windows runtime.
set -euo pipefail
ulimit -c 0
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
patches=patches/vkd3d-proton
mkdir -p "$tmp/libs/vkd3d"

header_patch() {
    awk -v target="$2" '
        /^--- / { if (active) exit; old = $0 }
        /^\+\+\+ / && $2 == "b/libs/vkd3d/" target { active = 1; print old }
        active { print }
    ' "$patches/$1.patch" | patch --batch --forward --fuzz=0 -p1 -d "$tmp" >/dev/null
}

header_patch window-pace window_pace.h
header_patch window-alloc-stats window_pace.h
header_patch window-alloc-stats window_alloc_stats.h
header_patch window-pace-2816 window_pace.h
cp "$tmp/libs/vkd3d/window_pace.h" "$tmp/libs/vkd3d/window_pace_baseline.h"
header_patch window-pace-tail window_pace.h

vulkan=external/Proton/vkd3d-proton/khronos/Vulkan-Headers/include
flags=(-std=c11 -Wall -Wextra -Werror)
if [[ ${SANITIZE:-0} == 1 ]]; then
    export ASAN_OPTIONS="${ASAN_OPTIONS:+$ASAN_OPTIONS:}detect_leaks=0"
    flags+=(-fsanitize=address,undefined -fno-sanitize-recover=all)
fi
"${CC:-cc}" "${flags[@]}" -I"$tmp/libs/vkd3d" -I"$vulkan" -o "$tmp/check" -x c - <<'C'
#include <assert.h>
#include <string.h>

#define window_pace baseline_pace
#define window_pace_reserve baseline_reserve
#define window_pace_exhausted baseline_exhausted
#include "window_pace_baseline.h"
#undef window_pace
#undef window_pace_reserve
#undef window_pace_exhausted
#undef VKD3D_WINDOW_PACE_H
#undef WINDOW_PACE_END_BYTES
#undef WINDOW_PACE_MAX_MS

#include "window_pace.h"
#include "window_alloc_stats.h"

#define MIB (1ull << 20)
#define SEC 1000000000ull

static void test_same_prefix(void)
{
    struct baseline_pace baseline = {0};
    struct window_pace pace = {0};
    uint64_t now = SEC;
    unsigned int i = 0, waited = 0;

    while (pace.bytes < 1536 * MIB)
    {
        uint64_t bytes = (7 + i % 47) * MIB + i;
        uint64_t remaining = 1536 * MIB - pace.bytes;
        uint32_t wait;

        if (remaining < bytes)
            bytes = remaining;
        now += (i++ % 4 == 0) ? SEC : SEC / 10;
        wait = window_pace_reserve(&pace, now, bytes);
        waited += wait != 0;
        assert(wait == baseline_reserve(&baseline, now, bytes));
        assert(pace.debt_ns == baseline.debt_ns && pace.spent_ms == baseline.spent_ms);
        assert(pace.bytes == baseline.bytes && pace.last_ns == baseline.last_ns);
    }
    assert(waited && pace.bytes == 1536 * MIB && !window_pace_exhausted(&pace));
}

static void test_one_burst_across_boundary(void)
{
    struct window_pace pace = {0};
    const uint64_t now = 20 * SEC;

    assert(window_pace_reserve(&pace, SEC, 1504 * MIB) == 750);
    assert(!window_pace_reserve(&pace, now, 64 * MIB));
    assert(pace.bytes == 1568 * MIB);
    assert(pace.debt_ns == SEC / 3 + SEC);
    /* Recent credit spans 16 MiB of fast work and 48 MiB of slow work.
     * The oldest 16 MiB of fast work is the amount exceeding the burst. */
    assert(window_pace_reserve(&pace, now, 16 * MIB) == 167);
    assert(window_pace_reserve(&pace, now, 16 * MIB) == 334);
    assert(window_pace_reserve(&pace, now - 1, 16 * MIB) == 750);
    assert(pace.last_ns == now);
}

static void test_late_rate(void)
{
    struct window_pace pace = {0};
    const uint64_t now = 20 * SEC;

    assert(window_pace_reserve(&pace, SEC, 1536 * MIB) == 750);
    assert(!window_pace_reserve(&pace, now, 64 * MIB));
    assert(pace.debt_ns == 2 * SEC);
    assert(window_pace_reserve(&pace, now, 8 * MIB) == 250);
    assert(window_pace_reserve(&pace, now + SEC / 4, 8 * MIB) == 250);
    assert(!window_pace_reserve(&pace, now + 5 * SEC, 64 * MIB));
    assert(pace.debt_ns == 2 * SEC);
}

static void test_volume_exhaustion(void)
{
    struct window_pace pace = {0};

    assert(!window_pace_reserve(&pace, SEC, 480 * MIB));
    assert(!window_pace_exhausted(&pace));
    assert(window_pace_reserve(&pace, UINT64_MAX, UINT64_MAX) == 750);
    assert(pace.bytes == 2816 * MIB && pace.debt_ns == 51 * SEC);
    assert(window_pace_exhausted(&pace));
    assert(!window_pace_reserve(&pace, UINT64_MAX, MIB));
    assert(pace.spent_ms == 750);
}

static void test_wait_exhaustion_and_alloc_stats(void)
{
    struct window_pace pace = {0};
    struct window_alloc_counters counters = {0};
    const uint64_t now = 20 * SEC;
    uint32_t wait;
    char csv[768];

    wait = window_pace_reserve(&pace, SEC, 1536 * MIB);
    window_alloc_pace_begin(&counters, wait, window_pace_exhausted(&pace));
    window_alloc_pace_end(&counters, wait, SEC + 750000000);
    assert(!window_pace_reserve(&pace, now, 64 * MIB));
    for (unsigned int i = 0; i < 200 && !window_pace_exhausted(&pace); ++i)
    {
        wait = window_pace_reserve(&pace, now, 5 * MIB);
        assert(wait && wait <= 750);
        window_alloc_pace_begin(&counters, wait, window_pace_exhausted(&pace));
        window_alloc_pace_end(&counters, wait, now);
    }
    assert(window_pace_exhausted(&pace) && pace.bytes < 2816 * MIB);
    assert(pace.spent_ms == 60000 && wait < 750);
    assert(counters.pace_exhausted && counters.reserved_ms == 60000 && counters.finished_ms == 60000);
    assert(!window_pace_reserve(&pace, now + SEC, MIB));
    assert(window_alloc_csv_row(csv, sizeof(csv), &counters, now + SEC, 1, false, true));
    assert(strstr(window_alloc_csv_header, ",pace_exhausted,"));
    assert(strstr(csv, ",0,60000,60000,"));
}

int main(void)
{
    test_same_prefix();
    test_one_burst_across_boundary();
    test_late_rate();
    test_volume_exhaustion();
    test_wait_exhaustion_and_alloc_stats();
    return 0;
}
C
"$tmp/check"
