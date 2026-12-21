#!/usr/bin/env bash
# Test the exact header in the standalone patch without building for Windows.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -f -- "$tmp/window_pace.h" "$tmp/check"; rmdir -- "$tmp"' EXIT
awk '/^\+\+\+ b\/libs\/vkd3d\/window_pace.h$/{h=1; next}
     h && /^--- /{exit}
     h && /^\+/{print substr($0,2)}' patches/vkd3d-proton/window-pace.patch >"$tmp/window_pace.h"
cc -std=c11 -Wall -Wextra -Werror -I"$tmp" -o "$tmp/check" -x c - <<'C'
#include <assert.h>
#include "window_pace.h"

#define MIB (1ull << 20)
#define SEC 1000000000ull
int main(void)
{
    struct window_pace p = {0};
    unsigned i;
    assert(!window_pace_reserve(&p, SEC, 479 * MIB));
    assert(!window_pace_reserve(&p, SEC, 65 * MIB));
    assert(window_pace_reserve(&p, SEC, 48 * MIB) == 500);
    assert(window_pace_reserve(&p, SEC + SEC/2, 24 * MIB) == 250);
    assert(window_pace_reserve(&p, SEC, 96 * MIB) == 750);
    assert(p.last_ns == SEC + SEC/2);
    assert(!window_pace_reserve(&p, 4*SEC, 64 * MIB));
    assert(window_pace_reserve(&p, 4*SEC, UINT64_MAX) == 750);
    assert(p.bytes == 2048 * MIB);
    assert(!window_pace_reserve(&p, 4*SEC, UINT64_MAX));
    p = (struct window_pace){0};
    assert(window_pace_reserve(&p, UINT64_MAX, UINT64_MAX) == 750);
    assert(p.bytes == 2048 * MIB);
    p = (struct window_pace){0};
    assert(!window_pace_reserve(&p, 0, 544 * MIB));
    for (i = 0; i < 100; ++i)
        assert(window_pace_reserve(&p, SEC*i, 4*MIB) <= 42);
    assert(p.spent_ms == 42);
    for (i = 0; i < 100; ++i)
        assert(window_pace_reserve(&p, 100*SEC, 8*MIB) <= 750);
    assert(p.spent_ms == 20000);
    assert(!window_pace_reserve(&p, 100*SEC, MIB));
    return 0;
}
C
"$tmp/check"
