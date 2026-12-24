#!/usr/bin/env python3
"""Back up and apply the low-load VR profile inside the isolated PICO test only."""
import argparse
import hashlib
import re
import shlex
import subprocess
import sys

# No wildcards or user supplied paths. Keep the backup outside the synced tree.
CHECK = r'''
set -eu
umask 077
cd files/imagefs/home
test "$(readlink xuser)" = ./xuser-4
cd xuser-4
test -f .stratos-ui-test
test -s .wine/drive_c/stratos-xr/MSFS2024.build
cfg=".wine/drive_c/users/xuser/AppData/Roaming/Microsoft Flight Simulator 2024/UserCfg.opt"
backup=.stratos-original-vr.opt
test -s "$cfg" && test ! -L "$cfg" || exit 1
'''
IDLE = r'''
if ps -A -o NAME | grep -qi 'FlightSimulator2024[.]exe'; then
    echo 'Close MSFS normally and wait for sync before changing settings.' >&2
    exit 1
fi
'''
QUAD_BLOCKS = (b"VolumetricClouds", b"OffscreenTerrainPreCaching")
QUAD_SCOPES = (b"Graphics", b"GraphicsVR")
QUAD_FIELDS = (b"Enabled", b"Quality")


def quad_settings(raw):
    """Return four block values. Report only expected names and parsed integers."""
    paths = {(scope, block): None for scope in QUAD_SCOPES for block in QUAD_BLOCKS}
    stack = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(b"{"):
            stack.append(line[1:])
            path = tuple(stack)
            if path in paths:
                if paths[path] is not None:
                    raise ValueError(f"Duplicate quad setting block {'/'.join(x.decode() for x in path)}")
                paths[path] = {}
        elif line == b"}":
            if not stack:
                raise ValueError("Unexpected closing brace")
            stack.pop()
        elif tuple(stack) in paths:
            field, *value = line.split()
            if field not in QUAD_FIELDS:
                continue
            path = tuple(stack)
            values = paths[path]
            label = "/".join(x.decode() for x in (*path, field))
            if field in values:
                raise ValueError(f"Duplicate quad setting {label}")
            if len(value) != 1 or not re.fullmatch(rb"[+-]?[0-9]{1,10}", value[0]):
                raise ValueError(f"Expected integer for quad setting {label}")
            values[field] = int(value[0])
    for path, values in paths.items():
        label = "/".join(x.decode() for x in path)
        if values is None:
            raise ValueError(f"Missing quad setting block {label}")
        for field in QUAD_FIELDS:
            if field not in values:
                raise ValueError(f"Missing quad setting {label}/{field.decode()}")
    return paths


def low_profile(raw, *, light_mirror=False, quad_10x=False, target_fps_vr=None):
    """Use version 66's actual low defaults. Leave desktop and package paths intact."""
    if not raw.startswith(b"Version 66\n") and not raw.startswith(b"Version 66\r\n"):
        raise ValueError("Unrecognized UserCfg version")
    if quad_10x:
        for path, values in quad_settings(raw).items():
            if values[b"Enabled"] != 1:
                label = "/".join(x.decode() for x in path)
                raise ValueError(f"{label} Enabled is {values[b'Enabled']}; --quad-10x requires Enabled 1")
    if target_fps_vr is not None and not (18 <= int(target_fps_vr) <= 120):
        raise ValueError("Invalid TargetFrameRateVR")
    output = []
    stack = []
    low = {}
    changed = set()
    seen_sections = set()
    fps_vr = str(int(target_fps_vr if target_fps_vr is not None else 36)).encode("ascii")
    video = {b"PrimaryScalingVR": b"0.750000", b"TargetFrameRateVR": fps_vr,
             b"DynamicSettingsVR": b"1"}
    if light_mirror or quad_10x:
        # This affects the desktop loading screen before the game enters VR.
        video.update({b"PrimaryScaling": b"0.700000",
                      b"HDR10": b"0",
                      b"TargetFrameRate": b"24"})
    if quad_10x:
        # Enable native Quad-Views eye-tracked foveated rendering + temporal TAA upscaling in VR.
        video.update({
            b"FoveatedRendering": b"1",
            b"FoveatedRenderingScale": b"0.500000",
            b"AntiAliasingVR": b"TAA",
            b"PrimaryScalingVR": b"0.670000",
        })
    for line in raw.splitlines(keepends=True):
        key = line.strip()
        if key.startswith(b"{"):
            stack.append(key[1:])
        elif key == b"}":
            if not stack:
                raise ValueError("Unexpected closing brace")
            stack.pop()
        elif stack and key:
            m = re.fullmatch(rb"([ \t]*)(\w+)([ \t]+)(\S+)([ \t\r\n]*)", line)
            if m:
                field, value = m[2], m[4]
                path = tuple(stack[1:]) + (field,)
                new = None
                if stack == [b"Video"] and field in video:
                    new = video[field]
                elif stack[0] == b"Graphics":
                    if quad_10x and len(path) == 2 and path[0] in QUAD_BLOCKS and field == b"Quality":
                        new = b"0"
                        low[path] = new
                    else:
                        low[path] = value
                elif stack[0] == b"GraphicsVR":
                    if path == (b"Preset",):
                        new = b"VRLow"
                    elif quad_10x and len(path) == 2 and path[0] in QUAD_BLOCKS and field == b"Quality":
                        new = b"0"
                    elif path in low and len(path) > 1:
                        new = low[path]
                if new is not None:
                    full_path = tuple(stack) + (field,)
                    if full_path in seen_sections:
                        raise ValueError("Duplicate setting in profile")
                    seen_sections.add(full_path)
                    changed.add(path)
                    line = m[1] + field + m[3] + new + m[5]
        output.append(line)
    expected = {(x,) for x in video} | {(b"Preset",), (b"Texture", b"Quality"),
                (b"Terrain", b"LoDFactor"), (b"SSR", b"Enabled"), (b"SSAO", b"Enabled")}
    if (stack or not expected <= changed or low.get((b"Preset",)) != b"Low"
            or low.get((b"Texture", b"Quality")) != b"3"):
        raise ValueError("Expected complete version 66 with a Low desktop preset")
    profile = b"".join(output)
    if quad_10x and any(values != {b"Enabled": 1, b"Quality": 0}
                        for values in quad_settings(profile).values()):
        raise ValueError("Generated quad settings must have Enabled 1 and Quality 0")
    return profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "apply", "restore"])
    parser.add_argument("--light-mirror", action="store_true",
                        help="Also reduce 2D startup and mirror cost (70%% TAA, SDR, dynamic target 24)")
    parser.add_argument("--quad-10x", action="store_true",
                        help="Request foveated rendering, 67%% VR TAA scaling and 70%% desktop scaling")
    parser.add_argument("--target-fps-vr", type=int, default=None,
                        help="Override TargetFrameRateVR (default 36 for 36->72Hz PTW/SpaceWarp, or 72 for uncapped test)")
    args = parser.parse_args()

    def device(cmd, data=None):
        return subprocess.check_output(["adb", "shell", "-T", shlex.join(
            ["run-as", "com.winlator.cmod", "sh", "-ec", CHECK + cmd])], input=data)

    if args.action == "restore":
        device(IDLE + r'''
test -s "$backup"
test ! -L "$backup"
cp "$cfg" .stratos-before-restore.opt
cp "$backup" "$cfg.restore" && mv "$cfg.restore" "$cfg"
cmp "$cfg" "$backup"
''')
        print("Original UserCfg restored. Previous copy kept.")
        return
    raw = device('cat "$cfg"')
    profile = low_profile(raw, light_mirror=args.light_mirror,
                          quad_10x=args.quad_10x, target_fps_vr=args.target_fps_vr)
    if args.quad_10x:
        actual = quad_settings(raw)
        planned = quad_settings(profile)
        for path, values in actual.items():
            label = "/".join(x.decode() for x in path)
            target = planned[path]
            print(f"{label} Enabled {values[b'Enabled']} -> {target[b'Enabled']}, "
                  f"Quality {values[b'Quality']} -> {target[b'Quality']}")
    else:
        for line in raw.splitlines():
            if line.strip().split(maxsplit=1)[:1] in ([b"Preset"], [b"PrimaryScalingVR"], [b"TargetFrameRateVR"],
                                                      [b"PrimaryScaling"], [b"HDR10"], [b"TargetFrameRate"],
                                                      [b"FoveatedRendering"], [b"AntiAliasingVR"], [b"FSRModeVR"]):
                print(line.strip().decode("ascii"))
    if raw == profile:
        print("Low-load VR profile already active on disk")
    elif args.action == "apply":
        # Reject races with the game or cloud sync. No deletion of original settings.
        digest = device(IDLE + 'sha256sum "$cfg"').split()[0].decode()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Settings changed during preparation")
        device(IDLE + r'''
test ! -L "$backup"
if ! test -e "$backup"; then cp "$cfg" "$backup"; fi
test -s "$backup"
cp "$cfg" .stratos-before-apply.opt
cat > "$cfg.stratos"
test "$(sha256sum "$cfg" | cut -d' ' -f1)" = ''' + digest + '\nmv "$cfg.stratos" "$cfg"', profile)
        if device('cat "$cfg"') != profile:
            raise ValueError("Settings changed during verification")
        print(f"Applied VRLow, {67 if args.quad_10x else 75}% VR scaling, "
              f"dynamic target {args.target_fps_vr or 36}. Original backed up.")
    else:
        print("Profile compatible. No writes.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc) if isinstance(exc, ValueError) else "PICO profile check failed")
