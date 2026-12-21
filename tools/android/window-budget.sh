#!/system/bin/sh
# adb shell -T run-as com.winlator.cmod sh -s < tools/android/window-budget.sh
# Export only byte offsets and numeric vkd3d heap statistics.
set -eu
prefix=files/imagefs/home/xuser-4
test -f "$prefix/.stratos-ui-test" && test ! -L "$prefix" || exit 1
file=$prefix/.wine/drive_c/stratos-xr/msfs-vkd3d.log
test -f "$file" && test ! -L "$file" || exit 1
exec 3<"$file"
size=$(stat -Lc '%s' /proc/$$/fd/3)
inode=$(stat -Lc '%i' /proc/$$/fd/3)
# Bound the snapshot to the size at open. Ignore incomplete trailing lines.
LC_ALL=C awk -v max="$size" -v id="$inode" '
BEGIN {print "inode end_byte event type size_kib total_mib budget_mib usage_mib"}
{
  n+=length($0)+1
  if(n>max) exit
  sub(/\r$/, "")
  if ($1 ~ /^[[:xdigit:]]+:info:vkd3d_config_flags_init_once:$/ && /,log_memory_budget/) {
    print id,n,"begin - - - - -"
    started=1
  }
  if (!started) next
  if ($1 ~ /^[[:xdigit:]]+:info:vkd3d_try_allocate_device_memory:$/ &&
      /: Allocated [0-9]+ KiB of (internal non-budgeted|budgeted) memory of type [0-9]+, new total allocated size [0-9]+ MiB[.]$/) {
    i=$(NF-6); sub(/,$/,"",i)
    print id,n,"alloc",i,$3,$(NF-1),"- -"
  }
  if ($1 ~ /^[[:xdigit:]]+:info:vkd3d_free_device_memory:$/ &&
      /: Freeing memory of type [0-9]+, new total allocated size [0-9]+ MiB[.]$/) {
    i=$(NF-6); sub(/,$/,"",i)
    print id,n,"free",i,"-",$(NF-1),"- -"
  }
  if ($1 ~ /^[[:xdigit:]]+:info:vkd3d_report_memory_budget:$/ &&
      /: Memory heap #[0-9]+( \[DEVICE_LOCAL\])?, size [0-9]+ MiB, budget: [0-9]+ MiB, usage: [0-9]+ MiB[.]$/) {
    i=$4; sub(/^#/,"",i); sub(/,$/,"",i)
    print id,n,"heap",i,"-",$(NF-7),$(NF-4),$(NF-1)
  }
}
END {if(!started) exit 1}
' <&3
