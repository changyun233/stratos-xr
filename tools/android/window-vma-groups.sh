#!/system/bin/sh
# adb shell -T run-as com.winlator.cmod sh -s GAME_PID [START_TICKS] < tools/android/window-vma-groups.sh
set +x
set -eu
export LC_ALL=C

header() {
    printf '%s\n' 'role	instance	class	perms	size_bucket_kib	mappings	size_kib	guard_before_4k	guard_after_4k	rss_kib	pss_kib	swappss_kib	anon_rss_kib	shared_clean_kib	private_dirty_kib'
}

# The address strings are used solely for adjacency. Never parse or print them as numbers.
groups() {
    awk -v role="$1" -v instance="$2" '
    BEGIN { field_n = split("Rss: Pss: SwapPss: Anonymous: Shared_Clean: Private_Dirty:", fields, " ") }
    function hex(value) { sub(/^0+/, "", value); return "h" tolower(value) }
    function classify(name, inode, dev,    tail) {
        if (name ~ /^\[anon_shmem:/ || name ~ /^\/?memfd:/ || name ~ /^\/dev\/(ashmem|shm)(\/|$)/ ||
            name ~ /^\/SYSV[[:xdigit:]]/) return "shmem"
        if (inode == "0" && dev ~ /^0+:0+$/ &&
            (name == "" || name ~ /^\[(anon:|anon_|heap\])/ || name ~ /^\[stack(:[0-9]+)?\]$/)) {
            if (name == "[anon:FEXMemJIT]") return "fex_jit_named"
            if (name == "[anon:FEXMem_OpDispatcher]") return "fex_ir_scratch_named"
            if (name == "[anon:FEXMem_Frontend]") return "fex_decode_scratch_named"
            if (name == "[anon:FEXMem_CPUBackend]") return "fex_asm_scratch_named"
            if (name ~ /^\[anon:FEXMem_(BlockLinks|Lookup|Lookup_L1)\]$/) return "fex_lookup_named"
            if (name == "[anon:scudo:primary]") return "scudo_primary_named"
            if (name == "[anon:scudo:secondary]") return "scudo_secondary_named"
            if (name == "[anon:libc_malloc]") return "libc_malloc_named"
            if (name ~ /^\[anon:stack_and_tls:[0-9]+\]$/) return "thread_stack_tls_named"
            return "anon"
        }
        if (name ~ /^\[/ || (inode == "0" && name == "")) return "special"
        if (name ~ /^\/dev\//) return "device"
        tail = tolower(name)
        if ((tail ~ /\/(lib|lib64)\// || tail ~ /\/windows\/system32\//) &&
            tail ~ /\/(libarm64ecfex\.dll|libfexcore\.so|libwow64fex\.dll)$/) return "fex_file_candidate"
        if (tail ~ /\/lib(64)?\/wine\/(aarch64|arm|i386|x86_64)-(unix|windows)\//) return "wine_file_candidate"
        return "file_other"
    }
    function bucket(sz,    i) {
        if (sz == 4 || sz == 8192 || sz == 16380 || sz == 16384 || sz == 32764 || sz == 32768 ||
            sz == 65532 || sz == 65536 || sz == 131068 || sz == 131072 || sz == 278528) return sz
        if (sz < 1024) return "lt1024"
        if (sz < 4096) return "1024-4095"
        if (sz < 16384) return "4096-16383"
        if (sz < 65536) return "16384-65535"
        if (sz < 131072) return "65536-131071"
        if (sz < 262144) return "131072-262143"
        return "ge262144"
    }
    function add(key, sz,    i, field) {
        count[key]++
        sizes[key] += sz
        for (i = 1; i <= field_n; i++) {
            field = fields[i]
            if (field in metric) { sums[key, i] += metric[field]; known[key, i]++ }
        }
    }
    function finish(    key, size, anon, guard) {
        if (!active) return
        if (!("Size:" in metric)) { bad = 1; return }
        size = metric["Size:"]
        if (start == end && size == 0 && !nonzero_memory) {
            previous_end = ""
            return
        }
        if (start == end || size < 1) { bad = 1; return }
        anon = (kind == "anon" || kind ~ /_named$/)
        guard = anon && perms == "---p" && size == 4 && ("Rss:" in metric) && metric["Rss:"] == 0
        key = kind SUBSEP perms SUBSEP (anon ? bucket(size) : "all")
        if (previous_end == start) {
            if (guard && previous_anon && !previous_guard) after[previous_key]++
            if (previous_guard && anon && !guard) before[key]++
        }
        previous_end = end
        previous_key = key
        previous_anon = anon
        previous_guard = guard
        mapped++
        add(key, size)
        add("total" SUBSEP "all" SUBSEP "all", size)
    }
    $0 == "@smaps-complete" { complete = 1; next }
    $1 ~ /^[[:xdigit:]]+-[[:xdigit:]]+$/ {
        if (complete || $2 !~ /^[r-][w-][x-][ps]$/ ||
            $3 !~ /^[[:xdigit:]]+$/ || $4 !~ /^[[:xdigit:]]+:[[:xdigit:]]+$/ || $5 !~ /^[0-9]+$/) {
            bad = 1
            next
        }
        finish()
        for (field in metric) delete metric[field]
        split($1, limits, "-")
        start = hex(limits[1])
        end = hex(limits[2])
        nonzero_memory = 0
        perms = $2
        kind = classify($6, $5, $4)
        active = 1
        next
    }
    active && $1 ~ /^[[:alpha:]][[:alnum:]_]*:$/ && $1 !~ /^(KernelPageSize|MMUPageSize):$/ &&
        $2 ~ /^[0-9]+$/ && $2 + 0 > 0 && $3 == "kB" { nonzero_memory = 1 }
    active && $1 ~ /^(Size|Rss|Pss|SwapPss|Anonymous|Shared_Clean|Private_Dirty):$/ {
        if (complete || $2 !~ /^[0-9]+$/ || $3 != "kB" || ($1 in metric)) bad = 1
        else metric[$1] = $2 + 0
    }
    END {
        finish()
        if (!mapped || !complete || bad) exit 1
        for (key in count) {
            split(key, group_fields, SUBSEP)
            printf "%s\t%s\t%s\t%s\t%s\t%.0f\t%.0f\t%.0f\t%.0f",
                   role, instance, group_fields[1], group_fields[2], group_fields[3],
                   count[key], sizes[key], before[key], after[key]
            for (i = 1; i <= field_n; i++) {
                value = (known[key, i] == count[key] ? sprintf("%.0f", sums[key, i]) : "-")
                printf "\t%s", value
            }
            printf "\n"
        }
    }'
}

classify_processes() {
    awk -v game="$game" '
        $1 ~ /^[1-9][0-9]*$/ {
            pid = $1
            name = tolower($0)
            sub(/^[[:space:]]*[0-9]+[[:space:]]+/, "", name)
            sub(/[[:space:]]+$/, "", name)
            gsub(/\\/, "/", name)
            if (name ~ /\/[.]([.])?\//) next
            if (pid == game && name ~ /(^|\/)msfs2024\/flightsimulator2024[.]exe$/) print pid, "game"
            else if (name ~ /(^|\/)stratosui\/steam[.]exe$/) print pid, "steam"
            else if (name ~ /(^|\/)stratosui\// && name ~ /\/steamwebhelper[.]exe$/) print pid, "helper"
        }'
}

valid_prefix() {
    prefix=files/imagefs/home/xuser-4
    marker=$prefix/.wine/drive_c/stratos-xr/MSFS2024.build
    test -d "$prefix" && test ! -L "$prefix" &&
        test -d "$prefix/.wine" && test ! -L "$prefix/.wine" &&
        test "$(readlink files/imagefs/home/xuser 2>/dev/null)" = ./xuser-4 &&
        test -f "$prefix/.stratos-ui-test" && test ! -L "$prefix/.stratos-ui-test" &&
        test -s "$marker" && test ! -L "$marker"
}

identity() {
    valid_prefix || return 1
    base=/proc/$1
    awk -v owner="$uid" '$1 == "Uid:" {ok = ($2 == owner && $3 == owner)} END {exit !ok}' "$base/status" 2>/dev/null ||
        return 1
    awk '{sub(/^.*\) /, ""); if ($1 !~ /^[ZXx]$/ && $20 ~ /^[0-9]+$/) print $20; else exit 1}' "$base/stat" 2>/dev/null
}

sample_processes() {
    games=0
    helpers=0
    steam=0
    while read -r pid role; do
        test -n "$pid" || continue
        before=$(identity "$pid") || continue
        test -n "$before" || continue
        case "$role" in
            game) test -z "$expected_ticks" || test "$before" = "$expected_ticks" || continue; ordinal=1 ;;
            steam) steam=$((steam + 1)); ordinal=$steam ;;
            helper) helpers=$((helpers + 1)); ordinal=$helpers ;;
            *) continue ;;
        esac
        sample=$(
            { if cat "/proc/$pid/smaps" 2>/dev/null; then printf '%s\n' '@smaps-complete'; fi; } |
                groups "$role" "$ordinal"
        ) || continue
        observed=$(ps -p "$pid" -o PID,NAME 2>/dev/null | classify_processes)
        test "$observed" = "$pid $role" || continue
        after=$(identity "$pid") || continue
        test "$before" = "$after" || continue
        test "$role" != game || games=$((games + 1))
        printf '%s\n' "$sample"
    done
    test "$games" -eq 1
}

if test "${1:-}" = --stdin; then
    test "$#" -eq 2 || exit 2
    case "$2" in game|steam|helper) ;; *) exit 2 ;; esac
    sample=$({ cat && printf '\n%s\n' '@smaps-complete'; } | groups "$2" 1) ||
        { printf '%s\n' 'Invalid or incomplete smaps.' >&2; exit 1; }
    header
    printf '%s\n' "$sample" | sort
    exit 0
fi

if test "$#" -lt 1 || test "$#" -gt 2 || test "${1:-}" = --help; then
    printf '%s\n' 'Usage: window-vma-groups.sh GAME_PID [START_TICKS] | --stdin {game|steam|helper}' >&2
    test "${1:-}" = --help && exit 0
    exit 2
fi

game=$1
expected_ticks=${2:-}
case "$game" in ''|0*|*[!0-9]*) exit 2 ;; esac
case "$expected_ticks" in *[!0-9]*) exit 2 ;; esac
valid_prefix || { printf '%s\n' 'Expected the isolated debug prefix.' >&2; exit 1; }
uid=$(id -u)
candidates=$(ps -A -o PID,NAME 2>/dev/null | classify_processes)
result=$(printf '%s\n' "$candidates" | sample_processes) ||
    { printf '%s\n' 'Game snapshot could not be verified.' >&2; exit 1; }
header
printf '%s\n' "$result" | sort
