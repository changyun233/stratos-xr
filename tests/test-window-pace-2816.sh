#!/usr/bin/env bash
# Exercise the actual allocation-diagnostic and alternate pacing headers.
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
cp "$tmp/libs/vkd3d/window_pace.h" "$tmp/libs/vkd3d/window_pace_original.h"
header_patch window-pace-2816 window_pace.h

vulkan=external/Proton/vkd3d-proton/khronos/Vulkan-Headers/include
cc -std=c11 -Wall -Wextra -Werror -I"$tmp/libs/vkd3d" -I"$vulkan" -o "$tmp/check" -x c - <<'C'
#include <assert.h>
#include <string.h>

#define window_pace original_window_pace
#define window_pace_reserve original_reserve
#define window_pace_exhausted original_exhausted
#include "window_pace_original.h"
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

static void record_wait(struct window_alloc_counters *trace, const struct window_pace *pace, uint32_t wait)
{
    bool exhausted = window_pace_exhausted(pace);
    if (wait || exhausted)
        window_alloc_pace_begin(trace, wait, exhausted);
}

static void test_volume_cap(void)
{
    struct original_window_pace original = {0};
    struct window_alloc_counters trace = {0};
    struct window_pace pace = {0};
    uint64_t now = SEC;
    uint32_t old_wait, wait;
    char csv[768];

    assert(!original_reserve(&original, now, 480 * MIB));
    assert(!window_pace_reserve(&pace, now, 480 * MIB));
    while (pace.bytes < 2048 * MIB)
    {
        old_wait = original_reserve(&original, now += SEC, 16 * MIB);
        wait = window_pace_reserve(&pace, now, 16 * MIB);
        assert(old_wait == wait);
        assert(original.bytes == pace.bytes && original.last_ns == pace.last_ns);
        assert(original.debt_ns == pace.debt_ns && original.spent_ms == pace.spent_ms);
    }
    assert(original_exhausted(&original));
    assert(!window_pace_exhausted(&pace));
    assert(!original_reserve(&original, now, 96 * MIB));
    wait = window_pace_reserve(&pace, now, 96 * MIB);
    assert(wait == 500);
    record_wait(&trace, &pace, wait);
    assert(window_alloc_csv_row(csv, sizeof(csv), &trace, 1, 1, false, true));
    assert(strncmp(csv, "1,1,0,1,0,1,0,1,500,0,0,", strlen("1,1,0,1,0,1,0,1,500,0,0,")) == 0);
    window_alloc_pace_end(&trace, wait, 2);

    now += SEC;
    while (pace.bytes < 2815 * MIB)
    {
        uint64_t remaining = 2815 * MIB - pace.bytes;
        assert(!window_pace_reserve(&pace, now += SEC, remaining < 64 * MIB ? remaining : 64 * MIB));
    }
    assert(!window_pace_exhausted(&pace));
    now += SEC;
    wait = window_pace_reserve(&pace, now, 2 * MIB);
    assert(!wait);
    assert(pace.bytes == 2816 * MIB);
    assert(pace.debt_ns == MIB * SEC / (96 * MIB));
    assert(window_pace_exhausted(&pace));
    record_wait(&trace, &pace, wait);
    assert(window_alloc_csv_row(csv, sizeof(csv), &trace, 3, 2, false, true));
    assert(strncmp(csv, "3,2,0,1,1,1,1,0,500,500,2,", strlen("3,2,0,1,1,1,1,0,500,500,2,")) == 0);
    assert(!window_pace_reserve(&pace, now + SEC, UINT64_MAX));
    assert(pace.bytes == 2816 * MIB && pace.spent_ms == 500);
}

static void test_wait_cap(void)
{
    struct window_pace pace = {0};
    struct window_alloc_counters trace = {0};
    uint32_t wait, final_wait = 0;

    assert(!window_pace_reserve(&pace, SEC, 544 * MIB));
    for (unsigned int i = 0; i < 100 && !window_pace_exhausted(&pace); ++i)
    {
        wait = window_pace_reserve(&pace, SEC, 32 * MIB);
        assert(wait && wait <= 750);
        record_wait(&trace, &pace, wait);
        final_wait = wait;
    }
    assert(window_pace_exhausted(&pace));
    assert(pace.bytes < 2816 * MIB && pace.spent_ms == 20000);
    assert(final_wait > 0 && final_wait < 750);
    assert(trace.pace_exhausted && trace.reserved_ms == 20000);
    assert(!window_pace_reserve(&pace, 2 * SEC, MIB));
}

int main(void)
{
    struct window_pace pace = {0};

    assert(strstr(window_alloc_csv_header, ",pace_exhausted,"));
    test_volume_cap();
    test_wait_cap();
    assert(window_pace_reserve(&pace, UINT64_MAX, UINT64_MAX) == 750);
    assert(pace.bytes == 2816 * MIB && window_pace_exhausted(&pace));
    assert(pace.debt_ns == (2816 - 480) * MIB * SEC / (96 * MIB));
    return 0;
}
C
"$tmp/check"
