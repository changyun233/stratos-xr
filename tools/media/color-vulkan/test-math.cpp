/* Exercise the actual shader arithmetic offline, without a Vulkan device. */
#include <cstdio>
#include <cstring>
#include <vector>
#define _Static_assert static_assert
#include "../color-speed/kernel.h"
#include "fixture.h"
using uint = uint32_t;
static std::vector<uint> input_words(N * 3 / 8), output_pixels(N);
#include "pixels.inc"
int main()
{
    std::vector<uint8_t> expected(N * 4);
    auto *src = reinterpret_cast<uint8_t *>(input_words.data());
    for (unsigned frame = 0; frame < 4; ++frame) {
        fill_frame(src, frame);
        reference(src, expected.data(), 0, GROUPS);
        for (uint row = 0; row < H; ++row)
            for (uint x = 0; x < W / 4; ++x) convert_four(x, row);
        if (std::memcmp(expected.data(), output_pixels.data(), N * 4)) return 1;
    }
    std::puts("PASS host integer arithmetic, four complete 4K frames");
}
