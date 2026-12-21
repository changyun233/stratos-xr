#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
bin=$(cd ../../.. && pwd)/build/color-speed
mkdir -p "$bin"
read -ra gst <<< "$(pkg-config --cflags --libs gstreamer-video-1.0)"
flags=(-std=c11 -Wall -Wextra -Werror -O3)
if [[ ${SANITIZE:-0} == 1 ]]; then flags+=(-fsanitize=address,undefined -fno-omit-frame-pointer); fi
"${CC:-cc}" "${flags[@]}" color.c "${gst[@]}" -o "$bin/host"
reject() {
    local result=0
    "$bin/host" "$@" > /dev/null 2>&1 || result=$?
    [[ $result == 2 ]] || { echo "Unexpected CLI status $result" >&2; exit 1; }
}
reject
reject 1
reject 1 1 1
for v in '' '-1' '+1' 0 '03' '3 ' ' 3' '3x' 1001 2147483648 999999999999999999999999; do
    reject "$v" 1
    reject 1 "$v"
done
reject 1 17
echo "PASS invalid arguments"
"$bin/host" 3 1
# Parallel GStreamer can differ from serial. Never turn that mismatch into a pass.
if [[ ${1:-} == --qemu ]]; then
    aarch64-linux-gnu-gcc -O3 -std=c11 -Wall -Wextra -Werror -static test-neon.c -o "$bin/test-neon"
    qemu-aarch64 "$bin/test-neon"
fi
