#!/system/bin/sh
# adb shell -T run-as com.winlator.cmod sh -s GAME_PID < tools/android/window-translation-memory.sh
set +x
set -eu
export LC_ALL=C

# All raw fields stay in this parser. Its output is a numeric record per role.
process_metrics() {
    awk -v role="$1" '
    function normalized(hex) {
        sub(/^0+/, "", hex)
        return "h" tolower(hex)
    }
    function finish_vma(    key, bucket) {
        if (!mappings) return
        if (!("Size:" in vma)) {
            bad_smaps = 1
            return
        }
        for (key in vma) {
            full_sum[key] += vma[key]
            full_known[key]++
        }
        if (prior_candidate != "" && prior_end == mapping_start && anonymous &&
            permissions == "---p" && vma["Size:"] == 4)
            guards[prior_candidate]++
        prior_candidate = ""
        prior_end = mapping_end
        if (!anonymous || substr(permissions, 3, 1) != "x") return

        bucket = vma["Size:"]
        if (bucket != 16380 && bucket != 32764 && bucket != 65532 && bucket != 131068)
            bucket = "other"
        else
            prior_candidate = bucket
        executable_count[bucket]++
        for (key in vma) {
            exec_sum[bucket, key] += vma[key]
            exec_known[bucket, key]++
        }
    }
    function global_field(key) {
        if (rollup_ok && (key in rolled)) return rolled[key]
        if (smaps_ok && full_known[key] == mappings) return full_sum[key]
        return "-"
    }
    function exec_field(bucket, key) {
        if (exec_known[bucket, key] == executable_count[bucket]) return exec_sum[bucket, key] + 0
        return "-"
    }
    $0 == "@rollup"     {section = "rollup"; next}
    $0 == "@rollup-ok"  {rollup_ok = 1; section = ""; next}
    $0 == "@status"     {section = "status"; next}
    $0 == "@smaps"      {section = "smaps"; next}
    $0 == "@smaps-ok"   {finish_vma(); smaps_ok = mappings && !bad_smaps; section = ""; next}
    section == "smaps" && $1 ~ /^[[:xdigit:]]+-[[:xdigit:]]+$/ && $2 ~ /^[r-][w-][x-][ps]$/ {
        finish_vma()
        for (key in vma) delete vma[key]
        mappings++
        split($1, limits, "-")
        mapping_start = normalized(limits[1])
        mapping_end = normalized(limits[2])
        permissions = $2
        anonymous = ($5 == "0" && (NF == 5 || $6 ~ /^\[anon:/))
        next
    }
    $2 ~ /^[0-9]+$/ && $3 == "kB" {
        if (section == "rollup" && $1 ~ /^(Pss|Pss_Anon|SwapPss):$/)
            rolled[$1] = $2 + 0
        if (section == "status" && $1 == "RssAnon:")
            rss_anon = $2 + 0
        if (section == "smaps" && mappings && $1 ~ /^(Size|Rss|Pss|SwapPss):$/) {
            if ($1 in vma) bad_smaps = 1
            vma[$1] = $2 + 0
        }
    }
    END {
        if (!smaps_ok) smaps_ok = 0
        anon_pss = rollup_ok && ("Pss_Anon:" in rolled) ? rolled["Pss_Anon:"] : "-"
        fallback = anon_pss == "-" && rss_anon != "" ? rss_anon : "-"
        print "P", role, global_field("Pss:"), anon_pss, fallback, global_field("SwapPss:"), smaps_ok
        if (smaps_ok) {
            n = split("16380 32764 65532 131068 other", buckets, " ")
            for (i = 1; i <= n; i++) {
                bucket = buckets[i]
                print "X", role, bucket, executable_count[bucket] + 0,
                      exec_sum[bucket, "Size:"] + 0, guards[bucket] + 0,
                      exec_field(bucket, "Rss:"), exec_field(bucket, "Pss:"), exec_field(bucket, "SwapPss:")
            }
        }
    }'
}

summarize() {
    awk '
    function record_memory(role,    i) {
        processes[role]++
        smaps_samples[role] += $7
        for (i = 3; i <= 6; i++)
            if ($i != "-") {
                memory[role, i] += $i
                memory_known[role, i]++
            }
    }
    function record_exec(role,    i) {
        for (i = 4; i <= 9; i++)
            if ($i != "-") {
                execute[role, $3, i] += $i
                exec_known[role, $3, i]++
            }
    }
    $1 == "P" {record_memory($2); record_memory("total")}
    $1 == "X" {record_exec($2); record_exec("total")}
    END {
        roles_n = split("steam steamwebhelper game total", roles, " ")
        bins_n = split("16380 32764 65532 131068 other", bins, " ")
        OFS = "\t"
        print "memory", "role", "sampled", "pss_kib", "pss_samples", "pss_anon_kib", "pss_anon_samples",
              "rss_anon_fallback_kib", "rss_anon_fallback_samples", "swappss_kib", "swappss_samples", "smaps_samples"
        for (r = 1; r <= roles_n; r++) {
            role = roles[r]
            printf "memory\t%s\t%d", role, processes[role]
            for (i = 3; i <= 6; i++)
                printf "\t%s\t%d", memory_known[role, i] ? sprintf("%.0f", memory[role, i]) : "-", memory_known[role, i]
            printf "\t%d\n", smaps_samples[role]
        }
        print "anon_exec", "role", "candidate_kib", "mappings", "size_kib", "trailing_guard_4k",
              "rss_kib", "rss_samples", "pss_kib", "pss_samples", "swappss_kib", "swappss_samples"
        for (r = 1; r <= roles_n; r++) {
            role = roles[r]
            for (q = 1; q <= bins_n; q++) {
                bucket = bins[q]
                printf "anon_exec\t%s\t%s", role, bucket
                for (i = 4; i <= 6; i++)
                    printf "\t%s", smaps_samples[role] ? sprintf("%.0f", execute[role, bucket, i]) : "-"
                for (i = 7; i <= 9; i++)
                    printf "\t%s\t%d", exec_known[role, bucket, i] ? sprintf("%.0f", execute[role, bucket, i]) : "-",
                           exec_known[role, bucket, i]
                printf "\n"
            }
        }
        if (!processes["game"]) exit 1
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
        if (pid == game && name ~ /(^|\/)msfs2024\/flightsimulator2024[.]exe$/)
            print pid, "game"
        else if (name ~ /(^|\/)stratosui\/steam[.]exe$/)
            print pid, "steam"
        else if (name ~ /(^|\/)stratosui\/([^\/]+\/)*steamwebhelper[.]exe$/ && name !~ /\/[.]([.])?\//)
            print pid, "steamwebhelper"
    }'
}

process_identity() {
    test "$(readlink files/imagefs/home/xuser 2>/dev/null)" = ./xuser-4 || return 1
    proc="/proc/$1"
    ticks=$(awk '{sub(/^.*\) /, ""); if ($1 !~ /^[ZXx]$/ && $20 ~ /^[0-9]+$/) print $20}' "$proc/stat" 2>/dev/null) ||
        return 1
    case "$ticks" in ''|*[!0-9]*) return 1 ;; esac
    awk -v owner="$uid" '$1 == "Uid:" {ok = ($2 == owner && $3 == owner)} END {exit !ok}' "$proc/status" 2>/dev/null ||
        return 1
    tr '\000' '\n' 2>/dev/null < "$proc/environ" |
        awk -v logical="$logical_root" -v physical="$physical_root" -v app_alias="$app_alias" '
        /^WINEPREFIX=/ {
            paths++
            v = substr($0, length("WINEPREFIX=") + 1)
            if (v == logical "/files/imagefs/home/xuser/.wine" ||
                v == logical "/files/imagefs/home/xuser-4/.wine" ||
                v == physical "/files/imagefs/home/xuser/.wine" ||
                v == physical "/files/imagefs/home/xuser-4/.wine" ||
                (app_alias != "" && (v == app_alias "/files/imagefs/home/xuser/.wine" ||
                                       v == app_alias "/files/imagefs/home/xuser-4/.wine")))
                matched++
        }
        END { exit !(paths == 1 && matched == 1) }' || return 1
    printf '%s\n' "$ticks"
}

collect() {
    while read -r pid role; do
        test -n "$pid" || continue
        before=$(process_identity "$pid") || continue
        base="/proc/$pid"
        sample=$(
            {
                printf '%s\n' '@rollup'
                if cat "$base/smaps_rollup" 2>/dev/null; then printf '\n%s\n' '@rollup-ok'; fi
                printf '\n%s\n' '@status'
                cat "$base/status" 2>/dev/null || :
                printf '\n%s\n' '@smaps'
                if cat "$base/smaps" 2>/dev/null; then printf '\n%s\n' '@smaps-ok'; fi
            } | process_metrics "$role"
        ) || continue
        observed=$(ps -p "$pid" -o PID,NAME 2>/dev/null | classify_processes)
        test "$observed" = "$pid $role" || continue
        after=$(process_identity "$pid") || continue
        test "$before" = "$after" || continue
        printf '%s\n' "$sample"
    done
}

self_test() {
    {
        process_metrics game <<'GAME_SAMPLE'
@rollup
Pss:                 800 kB
Pss_Anon:            400 kB
SwapPss:              30 kB
@rollup-ok
@status
RssAnon:             900 kB
@smaps
10000000-10fff000 rwxp 00000000 00:00 0 [anon:PRIVATE_MARKER]
Size:              16380 kB
Rss:                3000 kB
Pss:                2000 kB
SwapPss:              10 kB
10fff000-11000000 ---p 00000000 00:00 0 [anon:PRIVATE_MARKER]
Size:                  4 kB
Rss:                   0 kB
Pss:                   0 kB
SwapPss:               0 kB
11000000-12fff000 r-xp 00000000 00:00 0
Size:              32764 kB
Rss:                4000 kB
Pss:                3000 kB
SwapPss:              20 kB
13000000-13001000 ---p 00000000 00:00 0
Size:                  4 kB
Rss:                   0 kB
Pss:                   0 kB
SwapPss:               0 kB
14000000-17fff000 r-xp 00000000 00:00 0 [anon:PRIVATE_MARKER]
Size:              65532 kB
Rss:                5000 kB
Pss:                4000 kB
SwapPss:              30 kB
17fff000-18000000 ---p 00000000 00:00 0
Size:                  4 kB
Rss:                   0 kB
Pss:                   0 kB
SwapPss:               0 kB
18000000-1ffff000 r-xp 00000000 00:00 0
Size:             131068 kB
Rss:                1000 kB
Pss:                 700 kB
SwapPss:               5 kB
20000000-20001000 r-xp 00000000 00:00 0 [vdso]
Size:                  4 kB
Rss:                   4 kB
Pss:                   1 kB
SwapPss:               0 kB
21000000-21001000 r-xp 00000000 08:01 2 /PRIVATE_PATH
Size:                  4 kB
Rss:                   3 kB
Pss:                   2 kB
SwapPss:               0 kB
22000000-22001000 r-xp 00000000 00:00 0
Size:                  4 kB
Rss:                   1 kB
Pss:                   1 kB
SwapPss:               0 kB
@smaps-ok
GAME_SAMPLE
        process_metrics steamwebhelper <<'HELPER_SAMPLE'
@rollup
Pss:                 777 kB
@status
RssAnon:             200 kB
@smaps
40000000-41fff000 r-xp 00000000 00:00 0
Size:              32764 kB
Rss:                 234 kB
Pss:                 123 kB
@smaps-ok
HELPER_SAMPLE
        process_metrics steamwebhelper <<'PARTIAL_SAMPLE'
@rollup
Pss:                 500 kB
Pss_Anon:            280 kB
SwapPss:              22 kB
@rollup-ok
@smaps
50000000-53fff000 r-xp 00000000 00:00 0
Size:              65532 kB
Rss:                 800 kB
PARTIAL_SAMPLE
    } | summarize
}

if test "$#" -eq 1 && test "$1" = "--self-test"; then
    result=$(self_test)
    printf '%s\n' "$result" | awk '
    /PRIVATE|10000000|40000000/ {bad = 1}
    $1 == "memory" && $2 == "role" {memory_header = ($8 == "rss_anon_fallback_kib" && $12 == "smaps_samples")}
    $1 == "anon_exec" && $2 == "role" {exec_header = ($7 == "rss_kib" && $12 == "swappss_samples")}
    $1 == "memory" && $2 == "game" {
        game = ($3 == 1 && $4 == 800 && $6 == 400 && $8 == "-" && $10 == 30 && $12 == 1)
    }
    $1 == "memory" && $2 == "steamwebhelper" {
        helper = ($3 == 2 && $4 == 623 && $6 == 280 && $8 == 200 && $10 == 22 && $11 == 1 && $12 == 1)
    }
    $1 == "anon_exec" && $2 == "game" && $3 == "16380" {small = ($4 == 1 && $6 == 1 && $7 == 3000)}
    $1 == "anon_exec" && $2 == "game" && $3 == "65532" {large = ($4 == 1 && $6 == 1 && $9 == 4000)}
    $1 == "anon_exec" && $2 == "game" && $3 == "131068" {huge = ($4 == 1 && $6 == 0)}
    $1 == "anon_exec" && $2 == "game" && $3 == "other" {other = ($4 == 1 && $5 == 4)}
    $1 == "anon_exec" && $2 == "total" && $3 == "32764" {
        combined = ($4 == 2 && $5 == 65528 && $6 == 0 && $11 == 20 && $12 == 1)
    }
    END {exit !(memory_header && exec_header && game && helper && small && large && huge && other && combined && !bad)}'
    game=42
    selected=$(classify_processes <<'PROCESSES'
PID NAME
 11 C:\StratosUI\Steam.exe
 12 C:\StratosUI\bin\cef\cef.win64\steamwebhelper.exe
 13 C:\Steam\bin\cef\cef.win64\steamwebhelper.exe
 14 C:\StratosUI\..\Steam\steamwebhelper.exe
 15 C:\MSFS2024\FlightSimulator2024.exe
 42 C:\MSFS2024\FlightSimulator2024.exe
PROCESSES
    )
    test "$selected" = '11 steam
12 steamwebhelper
42 game'
    printf '%s\n' 'PASS synthetic process totals, fallbacks, candidate sizes, guard adjacency and privacy'
    exit 0
fi

if test "$#" -ne 1; then
    printf '%s\n' 'Usage: window-translation-memory.sh GAME_PID | --self-test' >&2
    exit 2
fi
game=$1
case "$game" in ''|0*|*[!0-9]*) printf '%s\n' 'Expected a positive game PID' >&2; exit 2 ;; esac
prefix=files/imagefs/home/xuser-4
marker=$prefix/.wine/drive_c/stratos-xr/MSFS2024.build
if ! { test -d "$prefix" && test ! -L "$prefix" &&
       test -d "$prefix/.wine" && test ! -L "$prefix/.wine" &&
       test "$(readlink files/imagefs/home/xuser 2>/dev/null)" = ./xuser-4 &&
       test -f "$prefix/.stratos-ui-test" && test ! -L "$prefix/.stratos-ui-test" &&
       test -s "$marker" && test ! -L "$marker"; }; then
    printf '%s\n' 'Expected the isolated debug prefix and game build marker' >&2
    exit 1
fi
uid=$(id -u)
logical_root=$(pwd)
physical_root=$(pwd -P)
app_alias=
case "$physical_root" in
    /data/data/com.winlator.cmod) app_alias=/data/user/0/com.winlator.cmod ;;
    /data/user/0/com.winlator.cmod) app_alias=/data/data/com.winlator.cmod ;;
esac
candidates=$(ps -A -o PID,NAME 2>/dev/null | classify_processes)
if ! printf '%s\n' "$candidates" | awk '$2 == "game" {found++} END {exit !(found == 1)}'; then
    printf '%s\n' 'Could not identify the requested game in the debug prefix' >&2
    exit 1
fi
if ! printf '%s\n' "$candidates" | collect | summarize; then
    printf '%s\n' 'The game process could not be verified through the snapshot' >&2
    exit 1
fi
