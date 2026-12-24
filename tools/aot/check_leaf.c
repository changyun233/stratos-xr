#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef GUEST_X86
#include <sys/mman.h>

typedef uint64_t (__attribute__((ms_abi)) *leaf_fn)(const void *, uint64_t, uint64_t);

static leaf_fn load_guest(const char *path)
{
    FILE *file = fopen(path, "rb");
    if (!file)
        return NULL;
    unsigned char *code = mmap(NULL, 4096, PROT_READ | PROT_WRITE,
                               MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (code == MAP_FAILED) {
        fclose(file);
        return NULL;
    }
    size_t size = fread(code, 1, 4096, file);
    int valid = size > 0 && feof(file) && !ferror(file);
    fclose(file);
    if (!valid || mprotect(code, 4096, PROT_READ | PROT_EXEC)) {
        munmap(code, 4096);
        return NULL;
    }
    return (leaf_fn)code;
}
#elif defined(CHECK_WINDOWS_DLL)
#include <windows.h>
#include "reference.h"

typedef uint64_t (*leaf_fn)(const void *, uint64_t, uint64_t);
#else
extern uint64_t lifted_leaf(const void *, uint64_t, uint64_t);
#endif

static uint64_t next(uint64_t *state)
{
    *state ^= *state << 13;
    *state ^= *state >> 7;
    *state ^= *state << 17;
    return *state;
}

int main(int argc, char **argv)
{
#ifdef GUEST_X86
    if (argc != 2)
        return 2;
    leaf_fn lifted_leaf = load_guest(argv[1]);
    if (!lifted_leaf) {
        fputs("Could not load guest code\n", stderr);
        return 2;
    }
#elif defined(CHECK_WINDOWS_DLL)
    if (argc != 2) {
        fputs("Pass the full Windows path of the test DLL\n", stderr);
        return 2;
    }
    HMODULE dll = LoadLibraryA(argv[1]);
    if (!dll) {
        fprintf(stderr, "LoadLibrary failed (%lu)\n", GetLastError());
        return 2;
    }
    leaf_fn lifted_leaf;
    FARPROC symbol = GetProcAddress(dll, "aot_leaf");
    if (!symbol) {
        fprintf(stderr, "GetProcAddress failed (%lu)\n", GetLastError());
        return 2;
    }
    _Static_assert(sizeof(lifted_leaf) == sizeof(symbol), "Incompatible function pointers");
    memcpy(&lifted_leaf, &symbol, sizeof(symbol));
#else
    (void)argc;
    (void)argv;
#endif
#ifdef CHECK_BYTE_LEAF
    _Alignas(8) unsigned char buffer[4096 + 8];
#else
    _Alignas(8) unsigned char buffer[64 * sizeof(uint64_t) + 8];
#endif
    uint64_t state = UINT64_C(0x5f65dcba9283f759);
    for (unsigned i = 0; i < 1024; ++i) {
        unsigned offset = (i / 65) % 8;
#ifdef CHECK_BYTE_LEAF
        const unsigned boundary_lengths[] = {0, 1, 8, 255, 256, 1024, 4095, 4096};
        const uint64_t boundary_seeds[] = {UINT64_MAX, 0, UINT64_C(0x1234567887654321), 1};
        unsigned length = i < 32 ? boundary_lengths[i / 4] : next(&state) % 4097;
        uint64_t seed = i < 32 ? boundary_seeds[i % 4] : next(&state);
        uint64_t expected = (uint32_t)seed;
        for (unsigned j = 0; j < length; ++j) {
            unsigned char value = i < 32 ? (unsigned char)j : (unsigned char)next(&state);
            buffer[offset + j] = value;
            expected += value >= 0x41 && value <= 0x5a ? value + 0x20 : value;
        }
#else
        unsigned length = i % 65;
        for (unsigned j = 0; j < length; ++j) {
            uint64_t value = i < 65 ? UINT64_MAX : next(&state);
            memcpy(buffer + offset + j * sizeof(value), &value, sizeof(value));
        }
        uint64_t seed = next(&state);
#endif
        const void *data = length ? buffer + offset : NULL;
        uint64_t actual = lifted_leaf(data, length, seed);
#ifdef CHECK_BYTE_LEAF
        if (actual != expected) {
            fprintf(stderr, "%04u: oracle expected %016" PRIx64 ", got %016" PRIx64 "\n",
                    i, expected, actual);
            return 1;
        }
#endif
#ifdef CHECK_WINDOWS_DLL
        if (actual != reference[i]) {
            fprintf(stderr, "%04u: expected %016" PRIx64 ", got %016" PRIx64 "\n",
                    i, reference[i], actual);
            return 1;
        }
#else
        printf("%04u %016" PRIx64 "\n", i, actual);
#endif
    }
#ifdef CHECK_WINDOWS_DLL
    FreeLibrary(dll);
    puts("Matched 1024 x86-64 reference cases through ARM64EC DLL");
#endif
}
