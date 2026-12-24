/*
 * Wine vendors the zlib core without the gz* file I/O sources and their
 * private header. The modern zutil.c allocator code needs no declarations
 * from that header, but includes it when the default allocators are enabled.
 * This build supplies the include without adding any gz* file I/O exports.
 */
#ifndef STRATOS_MIDDLEWARE_GZGUTS_H
#define STRATOS_MIDDLEWARE_GZGUTS_H
#endif
