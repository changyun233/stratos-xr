#pragma once
#include <stdint.h>

// Private fixture ABI. Offsets count uint64_t words for both input types.
// The caller owns the validated data pool, descriptors and result array.
struct job { uint32_t offset_words, length; };
_Static_assert(sizeof(struct job) == 8, "job layout");
typedef void (*batch_fn)(const uint64_t *, const struct job *, uint32_t, uint64_t, uint64_t *);

#ifdef BUILD_BATCH_DLL
__declspec(dllexport)
#endif
void aot_batch(const uint64_t *, const struct job *, uint32_t, uint64_t, uint64_t *);
