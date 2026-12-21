#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
root=$(cd ../../.. && pwd)
out=$root/build/color-vulkan
ndk=${ANDROID_NDK_HOME:-$root/build/android-sdk/ndk/27.0.12077973}
cc="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
mkdir -p "$out"
glslc --target-env=vulkan1.0 -O -I . color.comp -o "$out/color.spv"
spirv-val --target-env vulkan1.0 "$out/color.spv"
python3 - "$out" <<'PY'
import struct
import sys
from pathlib import Path
out = Path(sys.argv[1])
words = [f"0x{w:08x}u" for w, in struct.iter_unpack("<I", (out / "color.spv").read_bytes())]
rows = [", ".join(words[i:i + 8]) for i in range(0, len(words), 8)]
(out / "shader.h").write_text("static const uint32_t shader[] = {\n" + ",\n".join(rows) + "\n};\n")
PY
"$cc" -std=c11 -O3 -Wall -Wextra -Werror -DSTRATOS_GPU_BENCH -I"$out" color.c gpu.c -lvulkan \
    -Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384 -o "$out/color-vulkan"
"${CXX:-c++}" -std=c++17 -O2 -Wall -Wextra -Werror test-math.cpp -o "$out/test-math"
"$out/test-math"
sha256sum "$out/color-vulkan" "$out/color.spv"
