#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/build/xr-host-test"
NDK="$ROOT/build/android-sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang"
mkdir -p "$OUT"

echo "=== 1. Validate SPIR-V header magic & capabilities ==="
glslangValidator --target-env vulkan1.3 -V "$ROOT/tools/xr_host/qcom_blockmatch_mv.comp" -o "$OUT/qcom_blockmatch_mv.spv"
spirv-val --target-env vulkan1.3 "$OUT/qcom_blockmatch_mv.spv"
spirv-dis "$OUT/qcom_blockmatch_mv.spv" > "$OUT/qcom_blockmatch_mv.spvasm"
grep -q "TextureBlockMatch2QCOM" "$OUT/qcom_blockmatch_mv.spvasm"
python3 - <<PY
import struct, re, pathlib
spv = pathlib.Path("$OUT/qcom_blockmatch_mv.spv").read_bytes()
magic = struct.unpack("<I", spv[:4])[0]
assert magic == 0x07230203, hex(magic)
hdr = pathlib.Path("$ROOT/tools/xr_host/qcom_blockmatch_mv_spv.h").read_text()
words = [int(x, 16) for x in re.findall(r"0x([0-9a-fA-F]{8})u", hdr)]
assert len(words) * 4 == len(spv), (len(words)*4, len(spv))
assert words[0] == 0x07230203
assert struct.pack(f"<{len(words)}I", *words) == spv, "spv header out of sync with .comp"
print(f"SPIRV_HEADER_SYNC PASS: {len(words)} words, magic=0x{magic:08x}")
PY

echo "=== 2. Compile NDK r27 Android 28 host modules ==="
"$NDK" -O2 -Wall -Wextra -Werror -fPIC -c -I"$ROOT/tools/xr_host" -o "$OUT/stratos_quad_sgsr1.o" "$ROOT/tools/xr_host/stratos_quad_sgsr1.c"
"$NDK" -O2 -Wall -Wextra -Werror -fPIC -c -I"$ROOT/tools/xr_host" -o "$OUT/qcom_spacewarp_mv.o" "$ROOT/tools/xr_host/qcom_spacewarp_mv.c"
"$NDK" -O2 -Wall -Wextra -Werror -I"$ROOT/tools/xr_host" -o "$OUT/qcom_blockmatch_probe" "$ROOT/tools/xr_host/qcom_blockmatch_probe.c" -ldl -lm
file "$OUT/stratos_quad_sgsr1.o" "$OUT/qcom_spacewarp_mv.o" "$OUT/qcom_blockmatch_probe"

echo "=== 3. Host -O2 + ASan/UBSan unit tests (SGSR1, feather, PICO XOR, MV gate) ==="
cat > "$OUT/unit_main.c" <<'EOF'
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "stratos_quad_sgsr1.h"
#include "qcom_spacewarp_mv.h"

int main(void) {
    /* 1. PICO OS 6 layer settings: SR XOR Sharpen, max 2 SR layers */
    struct stratos_pico_ls_state st = { 0, 0 };
    uint64_t f0 = stratos_pico_sanitize_layer_settings(&st, 1u, 1, 1); /* SR wins over sharpen */
    assert(f0 == STRATOS_XR_LS_QUALITY_SR_BIT);
    uint64_t f1 = stratos_pico_sanitize_layer_settings(&st, 1u, 0, 0);
    assert(f1 == STRATOS_XR_LS_NORMAL_SR_BIT);
    uint64_t f2 = stratos_pico_sanitize_layer_settings(&st, 1u, 1, 0); /* 3rd SR layer blocked */
    assert(f2 == 0);
    uint64_t f3 = stratos_pico_sanitize_layer_settings(&st, 2u, 1, 0); /* Sharpen allowed */
    assert(f3 == STRATOS_XR_LS_QUALITY_SHARP_BIT);
    uint64_t f4 = stratos_pico_sanitize_layer_settings(&st, 0u, 0, 1);
    assert(f4 == STRATOS_XR_LS_NORMAL_SHARP_BIT);
    uint64_t f5 = stratos_pico_sanitize_layer_settings(&st, 0u, 0, 0);
    assert(f5 == 0);

    /* 2. 2.5 deg raised-cosine foveal feathering */
    float ff = stratos_feather_frac_from_deg(2.5f, 31.4f);
    assert(ff > 0.079f && ff < 0.081f);
    assert(fabsf(stratos_foveal_feather_alpha(0.5f, 0.5f, ff) - 1.0f) < 1e-6f);
    assert(fabsf(stratos_foveal_feather_alpha(0.0f, 0.5f, ff) - 0.0f) < 1e-6f);
    assert(fabsf(stratos_foveal_feather_alpha(1.0f, 0.5f, ff) - 0.0f) < 1e-6f);
    assert(fabsf(stratos_foveal_feather_alpha(0.5f, 0.0f, ff) - 0.0f) < 1e-6f);
    assert(fabsf(stratos_foveal_feather_alpha(ff * 0.5f, 0.5f, ff) - 0.5f) < 1e-5f);
    assert(fabsf(stratos_foveal_feather_alpha(ff, 0.5f, ff) - 1.0f) < 1e-6f);

    /* 3. SGSR v1 12-tap reference filter: flat stays flat, peak bounded (no ringing!) */
    float flat[16];
    for (int i = 0; i < 16; i++) flat[i] = 0.42f;
    assert(fabsf(stratos_sgsr1_ref_filter(flat, 0.5f, 0.5f, 2.0f) - 0.42f) < 1e-6f);

    float edge[16] = {
        0.1f, 0.1f, 0.1f, 0.1f,
        0.1f, 0.2f, 0.9f, 0.9f,
        0.1f, 0.2f, 0.9f, 0.9f,
        0.1f, 0.1f, 0.1f, 0.1f
    };
    float val = stratos_sgsr1_ref_filter(edge, 0.5f, 0.5f, 2.5f);
    assert(val >= 0.2f && val <= 0.9f); /* strict anti-ringing clamp */
    assert(val > 0.55f);                /* sharpens toward bright foreground */

    /* 4. Cockpit avionics zero-MV confidence gate */
    struct stratos_mv_gate_params gp = { 0.15f, 0.05f, 0.35f, 1u };
    float ox = -99.0f, oy = -99.0f;
    /* Clean terrain block passes */
    assert(stratos_mv_confidence_gate(&gp, 0.02f, 0.10f, 0.50f, 0.51f, 4.0f, 2.0f, &ox, &oy) == 1);
    assert(ox == 4.0f && oy == 2.0f);
    /* High SSD rejected */
    assert(stratos_mv_confidence_gate(&gp, 0.25f, 0.10f, 0.50f, 0.51f, 4.0f, 2.0f, &ox, &oy) == 0);
    assert(ox == 0.0f && oy == 0.0f);
    /* Cockpit high-frequency PFD digit gradient rejected */
    assert(stratos_mv_confidence_gate(&gp, 0.01f, 0.80f, 0.50f, 0.50f, 4.0f, 2.0f, &ox, &oy) == 0);
    assert(ox == 0.0f && oy == 0.0f);
    /* Depth discontinuity / disocclusion rejected */
    assert(stratos_mv_confidence_gate(&gp, 0.01f, 0.05f, 0.20f, 0.65f, 4.0f, 2.0f, &ox, &oy) == 0);
    assert(ox == 0.0f && oy == 0.0f);

    /* 5. SpaceWarp param validation */
    struct stratos_spacewarp_params sw = { 0.1f, 1000.0f, 0.0f, 1.0f, 240u, 222u, 1u, 0u };
    assert(stratos_spacewarp_validate_params(&sw) == 0);
    sw.near_z = -1.0f;
    assert(stratos_spacewarp_validate_params(&sw) != 0);
    sw.near_z = 0.1f; sw.min_depth = 0.8f; sw.max_depth = 0.2f;
    assert(stratos_spacewarp_validate_params(&sw) != 0);

    printf("XR_HOST_SR_INTERP_UNIT PASS\n");
    return 0;
}
EOF

cc -O2 -Wall -Wextra -Werror -I"$ROOT/tools/xr_host" \
    "$OUT/unit_main.c" "$ROOT/tools/xr_host/stratos_quad_sgsr1.c" "$ROOT/tools/xr_host/qcom_spacewarp_mv.c" \
    -lm -o "$OUT/unit_o2"
"$OUT/unit_o2"

cc -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer -Wall -Wextra -Werror -I"$ROOT/tools/xr_host" \
    "$OUT/unit_main.c" "$ROOT/tools/xr_host/stratos_quad_sgsr1.c" "$ROOT/tools/xr_host/qcom_spacewarp_mv.c" \
    -lm -o "$OUT/unit_asan"
"$OUT/unit_asan"

echo "=== 4. Shader source sanity check ==="
grep -q "sample_sgsr1" "$ROOT/tools/xr_host/stratos_quad_sgsr1.c"
grep -q "feather_alpha" "$ROOT/tools/xr_host/stratos_quad_sgsr1.c"
echo "TEST_XR_HOST_SR_INTERP PASS"
