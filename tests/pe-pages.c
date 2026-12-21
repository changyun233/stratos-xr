// Host-only test. Use synthetic buffers, never a game or client installation.
#include "../tools/android/pe-pages.c"
#include <assert.h>

static int file_backed(void *ptr)
{
    FILE *f = fopen("/proc/self/maps", "r");
    assert(f);
    char line[1024];
    int found = 0;
    while (fgets(line, sizeof(line), f)) {
        unsigned long a, b;
        if (sscanf(line, "%lx-%lx", &a, &b) == 2 && a <= (uintptr_t)ptr && b > (uintptr_t)ptr) {
            found = strstr(line, "/pages-") != NULL;
            break;
        }
    }
    fclose(f);
    return found;
}

int main(void)
{
    const size_t len = 3 * PAGE_BYTES;
    unsigned char *a = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    unsigned char *b = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    assert(a != MAP_FAILED && b != MAP_FAILED);
    memset(a, 42, len);
    memset(b, 42, len);
    a[len-1] = 77;
    share_pages(".", a, len-32, 16, 0);
    assert(file_backed(a) && !file_backed(a+len-1) && a[len-1] == 77);
    struct stat st;
    assert(!stat("pages-10", &st) && st.st_size == 2 * PAGE_BYTES && !(st.st_mode & 0222));
    a[0] = 123;
    share_pages(".", b, len-32, 16, 0);
    assert(file_backed(b) && b[0] == 42);
    b[1] = 1;
    assert(a[1] == 42 && a[0] == 123);
    // A changed source, short file, writable file or symlink must not replace the read.
    assert(!munmap(b,len));
    b = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    assert(b != MAP_FAILED);
    memset(b, 42, len);
    b[100] = 5;
    share_pages(".", b, len-32, 16, 0);
    assert(!file_backed(b) && b[100] == 5);
    b[100] = 42;
    share_pages(".", b, len, 16, 0);
    assert(!file_backed(b));
    assert(!chmod("pages-10",0600));
    share_pages(".", b, len-32, 16, 0);
    assert(!file_backed(b));
    assert(!chmod("pages-10",0400) && !symlink("pages-10", "pages-20"));
    share_pages(".", b, len-32, 32, 0);
    assert(!file_backed(b));
    assert(pread(-1,b,10,0) == -1 && errno == EBADF);
    assert(!munmap(a,len) && !munmap(b,len));
    return 0;
}
