#pragma once
#include <stdint.h>
#include <string.h>
#include <windows.h>

typedef uint64_t (*leaf_fn)(const void *, uint64_t, uint64_t);

static leaf_fn load_leaf(const char *path)
{
    HMODULE module = LoadLibraryA(path);
    if (!module)
        return NULL;
    FARPROC symbol = GetProcAddress(module, "aot_leaf");
    if (!symbol)
        return NULL;
    leaf_fn leaf;
    _Static_assert(sizeof(leaf) == sizeof(symbol), "Incompatible function pointers");
    memcpy(&leaf, &symbol, sizeof(leaf));
    return leaf;
}

static int ascending(const void *left, const void *right)
{
    double a = *(const double *)left, b = *(const double *)right;
    return (a > b) - (a < b);
}
