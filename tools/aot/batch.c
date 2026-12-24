#include "batch.h"

extern uint64_t lifted_leaf(const void *, uint64_t, uint64_t);

void aot_batch(const uint64_t *pool, const struct job *jobs, uint32_t count,
               uint64_t seed, uint64_t *results)
{
    for (uint32_t i = 0; i < count; ++i) {
        seed = lifted_leaf(pool + jobs[i].offset_words, jobs[i].length, seed);
        results[i] = seed;
    }
}
