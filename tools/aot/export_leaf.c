#include <stdint.h>

extern uint64_t lifted_leaf(const void *data, uint64_t length, uint64_t seed);

__declspec(dllexport)
uint64_t aot_leaf(const void *data, uint64_t length, uint64_t seed)
{
    return lifted_leaf(data, length, seed);
}
