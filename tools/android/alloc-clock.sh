#!/system/bin/sh
# adb shell -T sh -s GAME_PID START_TICKS ALLOC_FILE < tools/android/alloc-clock.sh
# Only the shell reads uptime. The app UID touches its own two clock files.
set -eu
p=$1 t=$2 file=$3
case $p:$t in *[!0-9:]*|:*|*:) exit 2;; esac
echo "$file" | grep -Eq '^window-alloc-[0-9]+-[0-9]+-[0-9]+[.]csv$' || exit 2
[ "${file##*/}" = "$file" ] || exit 2
inner='
set -eu
p=$1 t=$2 file=$3 op=$4
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test -f files/imagefs/home/xuser-4/.stratos-ui-test
cd files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr
test "$(sed "s/^.*) //" /proc/$p/stat | cut -d" " -f20)" = "$t"
test -f "$file" && test ! -L "$file"
readlink /proc/$p/fd/* 2>/dev/null | grep -Fqx "$PWD/$file"
tray=$(ps -A -o PID,NAME | grep "ClockStratosTray[.]exe$" | awk "{print \$1}")
case $tray in ""|*[!0-9]*) exit 3;; esac
base=$(readlink /proc/$tray/fd/* 2>/dev/null | sed -n "s_^.*/\(clock-[0-9a-f]\{16\}\)[.]req\$_\1_p")
echo "$base" | grep -Eq "^clock-[0-9a-f]{16}$"
test "${#base}" = 22
for f in $base.req $base.res; do
    test -f "$f" && test ! -L "$f" && test "$(stat -c %h "$f")" = 1
    if ! readlink /proc/$tray/fd/* 2>/dev/null | grep -Fqx "$PWD/$f"; then
        # Wine only duplicates the reply fd to the client on its first write.
        # A new empty pair is already open on the unique local wineserver.
        test "$f" = "$base.res" && test ! -s "$f" && test ! -s "$base.req" || exit 3
        server=$(pidof wineserver)
        case $server in ""|*[!0-9]*) exit 3;; esac
        for endpoint in $base.req $base.res; do
            readlink /proc/$server/fd/* 2>/dev/null | grep -Fqx "$PWD/$endpoint"
        done
    fi
done
n=$(stat -c %s "$base.req")
id=$(stat -c "%d:%i" "$file")
if test "$op" = init; then
    test "$n" -lt 5000 && test "$(stat -c %s "$base.res")" = "$((8*n))"
    echo "$base:$id:$n"
else
    test "$op" = "$base:$id:$n"
    test "$(stat -c %s "$base.res")" = "$((8*n))"
    printf "+" >> "$base.req"
    tries=0
    while test "$(stat -c %s "$base.res")" != "$((8*n+8))"; do
        tries=$((tries+1))
        test "$tries" -lt 50 || exit 4
        sleep 0.05
    done
    test "$(stat -c %s "$base.req")" = "$((n+1))"
    tail -c 8 "$base.res" | od -An -tu8 | tr -d " "
fi
'
sample() {
    run-as com.winlator.cmod sh -ec "$inner" sh "$p" "$t" "$file" "$1"
}
id=$(sample init)
read -r before _ </proc/uptime
stamp=$(sample "$id")
read -r after _ </proc/uptime
test "$(sample init)" = "${id%:*}:$((${id##*:}+1))"
printf "%s %s %s %s %s %s %s\n" "$p" "$t" "$file" "$id" "$before" "$stamp" "$after"
