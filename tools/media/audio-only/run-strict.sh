#!/system/bin/sh
# sh run-strict.sh /absolute/profile /absolute/strict-check /absolute/private-work command [args...]
set -eu
[ "$#" -ge 4 ] || exit 2
profile=$1; check=$2; work=$3; shift 3
for path in "$profile" "$check" "$work"; do
    case "$path" in *:*) exit 2;; /*) ;; *) exit 2;; esac
done
umask 077
state=$(LD_PRELOAD= mktemp -d "$work/gst-audio-only.XXXXXX")
trap 'rm -rf -- "$state"' EXIT
mkdir "$state/plugins"
for name in stratos stratosavaudio coreelements app playback isomp4 typefindfunctions videoparsersbad \
            videoconvertscale debug deinterlace videofilter asf audioconvert audioresample audioparsers; do
    [ -f "$profile/libgst$name.so" ] || { echo "Missing module $name" >&2; exit 1; }
    ln -s "$profile/libgst$name.so" "$state/plugins/libgst$name.so"
done
export GST_PLUGIN_SYSTEM_PATH_1_0='' GST_PLUGIN_SYSTEM_PATH=''
export GST_PLUGIN_PATH_1_0="$state/plugins" GST_PLUGIN_PATH="$state/plugins"
export GST_REGISTRY_1_0="$state/registry.bin" GST_REGISTRY="$state/registry.bin"
export GST_REGISTRY_UPDATE=yes
# These positive priorities mirror Winlator's WMA preferences. No blacklisting by rank.
export GST_PLUGIN_FEATURE_RANK='stratosh264dec:512,avdec_wmav1:512,avdec_wmav2:512,avdec_wmapro:512'
LD_PRELOAD= "$check"
"$@"
