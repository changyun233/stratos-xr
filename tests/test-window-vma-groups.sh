#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
probe=tools/android/window-vma-groups.sh

sample=$(sh "$probe" --stdin helper <<'SMAPS'
1000000000000100-1000000003fff100 rwxp 00000000 00:00 0 [anon:FEXMemJIT]
Size: 65532 kB
Rss: 8192 kB
Pss: 4096 kB
SwapPss: 2048 kB
Anonymous: 8192 kB
Shared_Clean: 0 kB
Private_Dirty: 8192 kB
1000000003fff100-1000000004000100 ---p 00000000 00:00 0
Size: 4 kB
Rss: 0 kB
Pss: 0 kB
SwapPss: 0 kB
1000000004000100-1000000008000100 rw-p 00000000 00:00 0 [anon:PRIVATE_NAME]
Size: 65536 kB
Rss: 20000 kB
Pss: 19999 kB
SwapPss: 15000 kB
Anonymous: 20000 kB
Shared_Clean: 0 kB
Private_Dirty: 20000 kB
1000000008000101-1000000008001101 ---p 00000000 00:00 0
Size: 4 kB
Rss: 0 kB
Pss: 0 kB
SwapPss: 0 kB
1000000009000000-1000000009100000 rw-p 00000000 00:00 0 [anon:FEXMem_BlockLinks]
Size: 1024 kB
Rss: 512 kB
Pss: 500 kB
SwapPss: 64 kB
1000000010000000-1000000010100000 r--p 00000000 00:01 4 /HOME_PRIVATE/lib/wine/aarch64-windows/ntdll.dll
Size: 1024 kB
Rss: 512 kB
Pss: 60 kB
SwapPss: 0 kB
Anonymous: 4 kB
Shared_Clean: 508 kB
Private_Dirty: 4 kB
1000000011000000-1000000011100000 r--p 00000000 00:01 5 /HOME_PRIVATE/FILE_PRIVATE.dll
Size: 1024 kB
Rss: 512 kB
Pss: 200 kB
SwapPss: 100 kB
1000000012000000-1000000012100000 rw-s 00000000 00:01 6 /memfd:PRIVATE_NAME (deleted)
Size: 1024 kB
Rss: 512 kB
Pss: 300 kB
SwapPss: 100 kB
1000000013000000-1000000013100000 rw-s 00000000 00:00 0 [anon_shmem:PRIVATE_NAME]
Size: 1024 kB
Rss: 24 kB
Pss: 11 kB
SMAPS
)

printf '%s\n' "$sample" | awk -F '\t' '
$1 == "helper" && NF != 15 {bad = 1}
$3 == "fex_jit_named" && $4 == "rwxp" && $5 == 65532 && $9 == 1 && $12 == 2048 {jit++}
$3 == "anon" && $4 == "rw-p" && $5 == 65536 && $8 == 1 && $9 == 0 && $12 == 15000 {large++}
$3 == "fex_lookup_named" && $6 == 1 && $11 == 500 && $12 == 64 {metadata++}
$3 == "wine_file_candidate" && $11 == 60 && $13 == 4 && $14 == 508 && $15 == 4 {wine++}
$3 == "file_other" && $11 == 200 && $12 == 100 {other++}
$3 == "shmem" && $6 == 2 && $11 == 311 && $12 == "-" {shmem++}
$3 == "total" && $6 == 9 && $11 == 25166 && $12 == "-" {total++}
END {exit !(!bad && jit == 1 && large == 1 && metadata == 1 && wine == 1 && other == 1 && shmem == 1 && total == 1)}
'

case "$sample" in *PRIVATE*|*100000000|*ntdll*) exit 1 ;; esac

empty=$(sh "$probe" --stdin game <<'SMAPS'
10000000-10001000 rw-p 00000000 00:00 0
Size: 4 kB
Rss: 4 kB
Pss: 4 kB
SwapPss: 0 kB
10001000-10001000 r-xp 00000000 00:01 11 /PRIVATE_EMPTY
Size: 0 kB
KernelPageSize: 4 kB
MMUPageSize: 4 kB
Rss: 0 kB
Pss: 0 kB
SwapPss: 0 kB
10001000-10002000 ---p 00000000 00:00 0
Size: 4 kB
Rss: 0 kB
Pss: 0 kB
SwapPss: 0 kB
SMAPS
)
printf '%s\n' "$empty" | awk -F '\t' '
$3 == "anon" && $4 == "rw-p" && $9 == 0 {adjacency_broken++}
$3 == "total" && $6 == 2 && $7 == 8 && $11 == 4 {unchanged_totals++}
END {exit !(adjacency_broken == 1 && unchanged_totals == 1)}
'
named=$(
    for label in scudo:primary scudo:secondary libc_malloc stack_and_tls:12345 scudo:primary_private; do
        printf '%s\n' "10000000-10001000 rw-p 00000000 00:00 0 [anon:$label]" \
            'Size: 4 kB' 'Rss: 4 kB' 'Pss: 4 kB' 'SwapPss: 0 kB'
    done | sh "$probe" --stdin game
)
printf '%s\n' "$named" | awk -F '\t' '
/12345|primary_private|scudo:/ {bad++}
$3 == "scudo_primary_named" || $3 == "scudo_secondary_named" ||
$3 == "libc_malloc_named" || $3 == "thread_stack_tls_named" || $3 == "anon" {
    if ($5 == "4" && $6 == 1 && $11 == 4) count++
}
$3 == "total" && $6 == 5 && $11 == 20 {total++}
END {exit !(!bad && count == 5 && total == 1)}
'
for metric in 'Pss: 1 kB' 'Swap: 1 kB' 'Referenced: 1 kB'; do
    if printf '%s\n' '10001000-10001000 r-xp 00000000 00:01 11 /PRIVATE_EMPTY' 'Size: 0 kB' "$metric" |
        sh "$probe" --stdin game >/dev/null 2>&1; then
        printf '%s\n' 'Unexpected acceptance of a nonzero metric in an empty mapping' >&2
        exit 1
    fi
done

if printf '%s\n' '10000000-10001000 rw-p 00000000 00:00 0' |
    sh "$probe" --stdin game >/dev/null 2>&1; then
    printf '%s\n' 'Unexpected acceptance of incomplete smaps' >&2
    exit 1
fi
if printf '%s\n' '10000000-10001000 rw-p 00000000 00:00 0' 'Size: 4 kB' 'Pss: 1 kB' 'Pss: 1 kB' |
    sh "$probe" --stdin game >/dev/null 2>&1; then
    printf '%s\n' 'Unexpected acceptance of duplicate metrics' >&2
    exit 1
fi
printf '%s\n' 'PASS VMA classes, high-address guard adjacency, memory sums, missing fields, privacy'
