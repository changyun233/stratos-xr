#!/system/bin/sh
# run-strict.sh has already built and audited an allow-listed registry.
set -eu
bundle=$1; audit=$2; work=$3; wine=$4; format=$5; test=$6
unset GST_DEBUG_FILE WINE_GST_REGISTRY_DIR GST_TRACERS
export STRATOS_CODEC_BINDER=1 GST_DEBUG_NO_COLOR=1 GST_REGISTRY_FORK=no
export GST_DEBUG='1,stratoscodec:4'
if [ "$test" = hash ]; then
    mkdir "$work/trace-plugins"
    ln -s "$bundle/libgstmf4kcaps.so" "$work/trace-plugins/"
    export GST_PLUGIN_PATH_1_0="$GST_PLUGIN_PATH_1_0:$work/trace-plugins"
    export GST_PLUGIN_PATH="$GST_PLUGIN_PATH_1_0"
    export GST_TRACERS=mf4kcaps GST_DEBUG='1,WINE:4,stratoscodec:4'
    LD_PRELOAD= "$audit"
fi
cd "$bundle"
# Only Wine gets the shims. Android utilities and the registry checks must not.
export STRATOS_MF4K_READY=1 LD_PRELOAD="$STRATOS_TEST_PRELOAD"
exec "$wine" "$bundle/MF4KProbe.exe" "$format" "$test"
