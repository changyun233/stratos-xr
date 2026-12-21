#ifndef STRATOS_METADATA_LAYOUT_H
#define STRATOS_METADATA_LAYOUT_H
#include <stdint.h>
#include <stddef.h>

/* Little-endian file shared only by the public fixture and its process-local observer. */
#define STRATOS_STATS_MAGIC UINT32_C(0x3153464d)
#define STRATOS_STATS_SAMPLE_PERIOD 64
enum metadata_op { META_STAT, META_LSTAT, META_FSTAT, META_FSTATAT, META_FSTATFS, META_ACCESS,
                   META_OPENDIR, META_FDOPENDIR, META_READDIR, META_CLOSEDIR, META_OP_COUNT };
struct metadata_row {
    uint64_t calls, negative_or_null, timed_calls, total_sample_ns;
};
struct metadata_file {
    uint32_t magic, phase; /* 0 inactive, 1 exact, 2 mixed, 3 absent */
    struct metadata_row rows[3][META_OP_COUNT];
};
_Static_assert(offsetof(struct metadata_file, rows) == 8, "wrong row alignment");
_Static_assert(sizeof(struct metadata_file) == 968, "unexpected metadata ABI");
#endif
