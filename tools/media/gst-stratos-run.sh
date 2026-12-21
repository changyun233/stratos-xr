#!/system/bin/sh
# Per-invocation process environment and registry for the H.264 probe.
# Usage: sh gst-stratos-run.sh /absolute/profile /absolute/private-work command [args...]
set -eu
audit=
if [ "${1:-}" = --audio ]; then
    [ "$#" -ge 5 ] || exit 2
    audit=$2
    shift 2
    case "$audit" in /*) ;; *) exit 2;; esac
fi
[ "$#" -ge 3 ] || exit 2
profile=$1
work=$2
shift 2
case "$profile" in /*) ;; *) exit 2;; esac
case "$work" in /*) ;; *) exit 2;; esac
case "$work" in *:*) exit 2;; esac
umask 077
# Winlator's controller may print a banner to stdout from preloaded command-line helpers.
state=$(LD_PRELOAD= mktemp -d "$work/gst-stratos.XXXXXX")
trap 'rm -rf -- "$state"' EXIT
mkdir "$state/plugins"
modules='stratos coreelements app playback isomp4 typefindfunctions videoparsersbad videoconvertscale debug deinterlace videofilter'
if [ -n "$audit" ]; then modules="$modules libav asf audioconvert audioresample audioparsers"; fi
for name in $modules; do
    [ -f "$profile/libgst$name.so" ] || { echo "Missing profile module $name" >&2; exit 1; }
    ln -s "$profile/libgst$name.so" "$state/plugins/libgst$name.so"
done
export GST_PLUGIN_SYSTEM_PATH_1_0='' GST_PLUGIN_SYSTEM_PATH=''
export GST_PLUGIN_PATH_1_0="$state/plugins" GST_PLUGIN_PATH="$state/plugins"
export GST_REGISTRY_1_0="$state/registry.bin" GST_REGISTRY="$state/registry.bin"
export GST_REGISTRY_UPDATE=yes
if [ -n "$audit" ]; then
    # Rank overrides apply at gst_init; the audit and Wine must be fresh processes.
    unset GST_PLUGIN_FEATURE_RANK
    ranks=$(LD_PRELOAD= "$audit" emit)
    export GST_PLUGIN_FEATURE_RANK="$ranks"
    LD_PRELOAD= "$audit" check
fi
"$@"
