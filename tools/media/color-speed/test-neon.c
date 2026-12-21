#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define TEST_NEON
#include "kernel.h"
static unsigned char s[N * 3 / 2], a[N * 4], b[N * 4];
int main(void)
{
    unsigned n = 12345;
    for (int j = 0; j < 3; j++) {
        for (int i = 0; i < N * 3 / 2; i++) {
            n = 1664525 * n + 1013904223;
            s[i] = n >> 24;
        }
        if (j == 1)
            for (int i = 0; i < N * 3 / 2; i++)
                s[i] = i % 256;
        if (j == 2)
            for (int i = N; i < N * 3 / 2; i++)
                s[i] = (i / W) % 2 ? 240 : 16;
        reference(s, a, 0, GROUPS);
        int workers = (int[]){8, 1, 16}[j];
        for (int i = 0; i < workers; i++)
            kernel(s, b, GROUPS * i / workers, GROUPS * (i + 1) / workers);
        if (memcmp(a, b, sizeof(a))) {
            for (int i = 0; i < N * 4; i++)
                if (a[i] != b[i]) {
                    printf("FAIL at %d ref=%d got=%d\n", i, a[i], b[i]);
                    return 1;
                }
        }
        printf("pass frame %d\n", j);
    }
}
