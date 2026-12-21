/* Native Linux experiment using the pinned Wine sources. Run via test-wine-dir-scan.sh. */
#include "file.c"
#include <assert.h>

static unsigned int reads, streams, eof_count;
static int marker_possible;

DIR *__real_fdopendir(int);
struct dirent *__real_readdir(DIR *);

DIR *__wrap_fdopendir(int fd)
{
    DIR *dir = __real_fdopendir(fd);
    if (dir) streams++;
    return dir;
}

struct dirent *__wrap_readdir(DIR *dir)
{
    int previous_errno = errno;
    struct dirent *entry;
    errno = 0;
    entry = __real_readdir(dir);
    reads++;
    if (!entry)
    {
        if (!errno) eof_count++;
        else marker_possible = 1;
    }
    else
    {
        const unsigned char *p = (const unsigned char *)entry->d_name;
        for (; *p; p++)
            if (*p >= 128 || *p == '?') marker_possible = 1;
    }
    if (!errno) errno = previous_errno;
    return entry;
}

static void create_item(const char *path)
{
    int fd = open(path, O_CREAT | O_EXCL | O_WRONLY, 0600);
    assert(fd >= 0 && !close(fd));
}

/* Reproduce the ordinary and final/open_reparse component calls from lookup_unix_name.
 * For this experiment only, a complete ASCII scan of the private unmodified directory
 * with no '?' permits trying the fallback with exact matching only. */
static NTSTATUS lookup(const char *query, int use_hint, int create_between, char *path)
{
    WCHAR name[MAX_DIR_ENTRY_LEN];
    NTSTATUS status;
    unsigned int length = ntdll_umbstowcs(query, strlen(query), name, MAX_DIR_ENTRY_LEN - 1);
    int can_skip;
    strcpy(path, ".");
    reads = streams = eof_count = marker_possible = 0;
    status = find_file_in_dir(AT_FDCWD, path, 1, name, length, FALSE);
    if (status != STATUS_OBJECT_NAME_NOT_FOUND) return status;
    can_skip = use_hint && eof_count == 1 && !marker_possible;
    if (create_between) create_item("nONE000.txt?");
    name[length++] = '?';
    return find_file_in_dir(AT_FDCWD, path, 1, name, length, can_skip);
}

static void check(const char *query, const char *expected, int use_hint)
{
    char path[MAX_DIR_ENTRY_LEN + 4];
    NTSTATUS status = lookup(query, use_hint, 0, path);
    if (!expected) assert(status == STATUS_OBJECT_NAME_NOT_FOUND);
    else assert(status == STATUS_SUCCESS && !strcmp(path + 2, expected));
}

static void load_case_tables(const char *path)
{
    FILE *stream = fopen(path, "rb");
    long size;
    USHORT *table;
    assert(stream && !fseek(stream, 0, SEEK_END) && (size = ftell(stream)) > 4);
    rewind(stream);
    assert((table = malloc(size)) && fread(table, 1, size, stream) == (size_t)size);
    assert(!fclose(stream));
    uctable = table + 2;
    lctable = table + table[1] + 2;
}

int main(int argc, char **argv)
{
    char item[32], path[MAX_DIR_ENTRY_LEN + 4];
    int i, use_hint;
    assert(argc == 2);
    load_case_tables(argv[1]);
    for (i = 0; i < 256; i++)
    {
        snprintf(item, sizeof(item), "Item%03d.txt", i);
        create_item(item);
    }

    for (use_hint = 0; use_hint <= 1; use_hint++)
    {
        check("Item000.txt", "Item000.txt", use_hint);
        assert(!streams && !reads);
        check("iTEM000.TXT", "Item000.txt", use_hint);
        assert(streams == 1 && !eof_count);
        check("None000.txt", NULL, use_hint);
        assert(streams == (use_hint ? 1 : 2) && eof_count == streams && reads == 259 * streams);
        printf("stable missing, hint=%d, streams=%u, readdir=%u\n", use_hint, streams, reads);
    }

    create_item("nONE000.txt?");
    for (use_hint = 0; use_hint <= 1; use_hint++)
        check("None000.txt", "nONE000.txt?", use_hint);
    create_item("noNe000.Txt");
    for (use_hint = 0; use_hint <= 1; use_hint++)
        check("None000.txt", "noNe000.Txt", use_hint);
    assert(!unlink("nONE000.txt?") && !unlink("noNe000.Txt"));
    create_item("Caf\xc3\xa9?");
    for (use_hint = 0; use_hint <= 1; use_hint++)
        check("CAF\xc3\x89", "Caf\xc3\xa9?", use_hint);
    assert(!unlink("Caf\xc3\xa9?"));

    assert(lookup("None000.txt", 0, 1, path) == STATUS_SUCCESS);
    assert(!strcmp(path, "./nONE000.txt?") && !unlink("nONE000.txt?"));
    assert(lookup("None000.txt", 1, 1, path) == STATUS_OBJECT_NAME_NOT_FOUND);
    check("None000.txt", "nONE000.txt?", 1);
    puts("inter-scan create, two scans=found, one scan + exact stat=missing; next lookup=found");
    return 0;
}
