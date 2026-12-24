/* Windows file and parser microbenchmark. Only accesses generated manifest fixtures. */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "metadata-layout.h"

enum { entries = 256 };
static const char row[] = "level=1350,tags=356,objects=13862,bytes=4285\n";

static void die(const char *what)
{
    fprintf(stderr, "%s failed (%lu)\n", what, GetLastError());
    exit(2);
}

static LONGLONG qpc(void)
{
    LARGE_INTEGER t;
    if (!QueryPerformanceCounter(&t)) die("QueryPerformanceCounter");
    return t.QuadPart;
}

static void lookup(const char *dir, const char *phase, const char *pattern, int expected,
                   LONGLONG freq, struct metadata_file *stats, LONG phase_id)
{
    char path[MAX_PATH];
    unsigned hits = 0;
    if (stats) InterlockedExchange((LONG *)&stats->phase, phase_id);
    LONGLONG t = qpc();
    for (unsigned rep = 0; rep < 8; ++rep)
        for (unsigned i = 0; i < entries; ++i)
        {
            char item[32];
            snprintf(item, sizeof item, pattern, i);
            snprintf(path, sizeof path, "%s/%s", dir, item);
            if (GetFileAttributesA(path) != INVALID_FILE_ATTRIBUTES) ++hits;
            else if (GetLastError() != ERROR_FILE_NOT_FOUND) die("GetFileAttributes");
        }
    LONGLONG elapsed = qpc() - t;
    if (stats) InterlockedExchange((LONG *)&stats->phase, 0);
    if (hits != (unsigned)expected) die("unexpected hits");
    printf("%s,2048,%.3f,%u\n", phase, (double)elapsed*1000/freq,hits);
}

static struct metadata_file *connect_stats(const char *name)
{
    if (strncmp(name, ".stratos-metadata.", 18) || strlen(name) != 24 ||
        strspn(name + 18, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") != 6) {
        fprintf(stderr, "Invalid statistics file name\n");
        exit(2);
    }
    HANDLE file = CreateFileA(name, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                              NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE || GetFileSize(file, NULL) != sizeof(struct metadata_file))
        die("open statistics");
    HANDLE mapping = CreateFileMappingA(file, NULL, PAGE_READWRITE, 0, 0, NULL);
    if (!mapping) die("create statistics mapping");
    struct metadata_file *page = MapViewOfFile(mapping, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, sizeof(*page));
    if (!page || InterlockedCompareExchange((LONG *)&page->magic, 0, 0) != STRATOS_STATS_MAGIC)
        die("statistics library did not initialize for this probe");
    CloseHandle(mapping);
    CloseHandle(file);
    return page;
}

int main(int argc, char **argv)
{
    if (argc != 1 && (argc != 3 || strcmp(argv[1], "--metadata"))) return 2;
    struct metadata_file *stats = argc == 3 ? connect_stats(argv[2]) : NULL;
    LARGE_INTEGER freq;
    char dir[64], path[128], data[sizeof row] = {0};
    if (!QueryPerformanceFrequency(&freq)) die("QueryPerformanceFrequency");
    snprintf(dir, sizeof dir, "stratos-open-%lu-%llu", GetCurrentProcessId(),
             (unsigned long long)GetTickCount64());
    if (!CreateDirectoryA(dir, NULL)) die("CreateDirectory");
    for (unsigned i = 0; i < entries; ++i)
    {
        snprintf(path, sizeof path, "%s/Item%03u.txt", dir, i);
        HANDLE f = CreateFileA(path, GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
        DWORD n;
        if (f == INVALID_HANDLE_VALUE || !WriteFile(f,row,sizeof row - 1,&n,NULL) ||
            n != sizeof row - 1 || !CloseHandle(f)) die("prepare");
    }
#ifdef STRATOS_PACKAGE_FIXTURE
    /* Populate outside the cache scope. Only expose a complete directory. */
    char package[64];
    snprintf(package, sizeof package, "MSFS2024/Packages/%s", dir);
    if (!MoveFileA(dir, package)) die("publish fixture");
    strcpy(dir, package);
    snprintf(path, sizeof path, "%s/Item000.txt", dir);
#endif
    puts("phase,operations,elapsed_ms,result");
    lookup(dir, "exact", "Item%03u.txt", 2048, freq.QuadPart, stats, 1);
    lookup(dir, "mixed", "iTEM%03u.TXT", 2048, freq.QuadPart, stats, 2);
    lookup(dir, "absent", "None%03u.txt", 0, freq.QuadPart, stats, 3);
    if (stats) {
        InterlockedExchange((LONG *)&stats->phase, 0);
        UnmapViewOfFile(stats);
    }
    HANDLE f = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    DWORD n;
    if (f == INVALID_HANDLE_VALUE || !ReadFile(f, data, sizeof(data)-1, &n, NULL) ||
        n != sizeof(data)-1 || !CloseHandle(f)) die("read");
    LONGLONG t = qpc();
    uint64_t sum = 0;
    for (unsigned i = 0; i < 200000; ++i)
    {
        unsigned value = 0;
        for (size_t j = 0; j < n; ++j)
            if (data[j] >= '0' && data[j] <= '9') value = 10 * value + (unsigned)(data[j]-'0');
            else { sum += value; value = 0; }
    }
    if (sum != UINT64_C(3970600000)) die("parse totals");
    printf("decimal_parse,200000,%.3f,%llu\n",(double)(qpc()-t)*1000/freq.QuadPart,(unsigned long long)sum);
    for (unsigned i = 0; i < entries; ++i)
    {
        snprintf(path, sizeof path, "%s/Item%03u.txt", dir, i);
        if (!DeleteFileA(path)) die("cleanup file");
    }
    if (!RemoveDirectoryA(dir)) die("cleanup dir");
    return 0;
}
