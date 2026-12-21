#!/system/bin/sh
# Run in a private, Wine-accessible directory. Arguments: /path/to/wine64 /path/to/libstratos_metadata.so /path/to/open-arm64ec.exe
set -eu
test "$#" -eq 3 || exit 2
case "$1" in /*/wine64|/*/wine) ;; *) exit 2 ;; esac
case "$2" in /*/libstratos_metadata.so) ;; *) exit 2 ;; esac
case "${3##*/}" in open-arm64ec.exe|open-x86_64.exe) ;; *) exit 2 ;; esac
case "$3" in /*) ;; *) exit 2 ;; esac
test -x "$1" && test -f "$2" && test -f "$3" || exit 2
umask 077
# Winlator's controller preload prints a banner even in external utilities.
# Keep the inherited Wine preloads out of just these two toybox commands so
# the banner cannot become part of the temporary file name.
file=$(LD_PRELOAD= mktemp .stratos-metadata.XXXXXX)
LD_PRELOAD= truncate -s 968 "$file"
export STRATOS_METADATA_PID=$$ STRATOS_METADATA_PROBE=${3##*/}
export LD_PRELOAD="$2${LD_PRELOAD:+:$LD_PRELOAD}"
printf 'Statistics file %s\n' "$file"
# Android mksh closes persistent descriptors at exec. Attach it to this
# command so the library constructor receives the file in the target PID.
exec "$1" "$3" --metadata "$file" 9<>"$file"
