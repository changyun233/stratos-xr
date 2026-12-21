"""Collect process-bound evidence for the private hardware-only video profile."""

import hashlib
from pathlib import Path
import re
import shlex
import subprocess


ROOT = Path(__file__).resolve().parents[1]
PROFILE = re.compile(r"/data/(?:user/0|data)/com[.]winlator[.]cmod/files/imagefs/home/xuser-4/hwavc\.[A-Za-z0-9]{6}")
PROFILE_NAME = re.compile(r"hwavc\.[A-Za-z0-9]{6}")
DIGEST = re.compile(r"[0-9a-f]{64}")
INODE = re.compile(r"[1-9][0-9]*")
IDENTITY = re.compile(r"[0-9]+:[1-9][0-9]*")
DECODER = "c2.qti.avc.decoder"
RANKS = {"stratosh264dec:512", "avdec_wmav1:512", "avdec_wmav2:512", "avdec_wmapro:512"}
PLUGINS = {
    "coreelements", "app", "typefindfunctions", "videoparsersbad", "videoconvertscale", "playback",
    "isomp4", "debug", "deinterlace", "videofilter", "asf", "audioconvert", "audioresample",
    "audioparsers", "volume", "wavparse", "ogg", "vorbis", "opus", "mpg123", "flac",
    "videobox", "videocrop", "videorate", "audiomixer", "alsa", "ximagesink", "stratos", "stratosavaudio",
}
ENV = {
    "STRATOS_CODEC_BINDER", "GST_REGISTRY_FORK", "GST_PLUGIN_FEATURE_RANK", "GST_DEBUG", "GST_DEBUG_FILE",
    "GST_DEBUG_NO_COLOR", "GST_PLUGIN_SYSTEM_PATH", "GST_PLUGIN_SYSTEM_PATH_1_0", "GST_PLUGIN_PATH",
    "GST_PLUGIN_PATH_1_0", "GST_REGISTRY", "GST_REGISTRY_1_0",
}
RECORD = re.compile(
    r"hardware-output component=([A-Za-z0-9._-]+) size=([0-9]+)x([0-9]+) format=(NV12|I420) "
    r"standard=([0-9]+) range=([0-9]+) transfer=([0-9]+) frames=([0-9]+) elapsed_us=([0-9]+) total=([0-9]+)"
)


def _guard(pid):
    return f"""
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test -f files/imagefs/home/xuser-4/.stratos-ui-test
ps -A -o PID,NAME | awk '$1 == {pid} && /MSFS2024.*FlightSimulator2024[.]exe$/ {{ok=1}} END {{exit !ok}}'
uid=$(id -u)
test "$(awk '$1 == "Uid:" {{ print $2, $3; exit }}' /proc/{pid}/status)" = "$uid $uid"
start_ticks() {{ sed 's/^.*) //' /proc/{pid}/stat | awk '$1 !~ /^[ZXx]$/ && $20 ~ /^[0-9]+$/ {{print $20}}'; }}
ticks=$(start_ticks)
test -n "$ticks"
"""


def _environment(pid, device, *, gpu_color=False):
    keys = "|".join(sorted(ENV))
    # Keep NUL as the only record boundary. Never return unrelated values from
    # the process environment, including account/session data.
    raw = device(_guard(pid) + fr"""
printf 'ticks=%s\n' "$ticks"
tr '\000\n' '\n\t' < /proc/{pid}/environ | awk '
    /^({keys})=/ {{ print; next }}
    /^(GST_|STRATOS_CODEC_|MEDIACONV_)/ {{ unexpected=1 }}
    END {{ if (unexpected) print "unexpected_setting=1" }}'
test "$(start_ticks)" = "$ticks"
""")
    values = {}
    for line in raw.decode("ascii").split("\n"):
        if not line:
            continue
        key, separator, value = line.partition("=")
        if not separator or key in values or key not in ENV | {"ticks", "unexpected_setting"}:
            raise ValueError("Unusable process environment evidence")
        values[key] = value
    if "unexpected_setting" in values:
        raise ValueError("Unexpected GStreamer, codec, or media-conversion environment setting")
    ticks = values.pop("ticks", "")
    if not re.fullmatch(r"[0-9]+", ticks):
        raise ValueError("No live game process identity")
    plugin_path = values.get("GST_PLUGIN_PATH_1_0", "")
    profile = plugin_path.removesuffix("/plugins")
    if not PROFILE.fullmatch(profile) or plugin_path != profile + "/plugins":
        raise ValueError("Game process has no private hardware video profile")
    required = {
        "STRATOS_CODEC_BINDER": "1", "GST_REGISTRY_FORK": "no",
        "GST_DEBUG": "stratoscodec:4,videoconvertscale:4" if gpu_color else "stratoscodec:4",
        "GST_DEBUG_FILE": profile + "/video-%p.log", "GST_DEBUG_NO_COLOR": "1",
    }
    for suffix in ("", "_1_0"):
        required["GST_PLUGIN_SYSTEM_PATH" + suffix] = profile + "/empty"
        required["GST_PLUGIN_PATH" + suffix] = profile + "/plugins"
        required["GST_REGISTRY" + suffix] = profile + "/registry.bin"
    if any(values.get(key) != value for key, value in required.items()):
        raise ValueError("The game process is not using the complete private hardware settings")
    ranks = values.get("GST_PLUGIN_FEATURE_RANK", "").split(",")
    if set(ranks) != RANKS or len(ranks) != len(RANKS):
        raise ValueError("The game process is not using the hardware and audio-only rank list")
    required["GST_PLUGIN_FEATURE_RANK"] = ",".join(ranks)
    return ticks, profile, required


def _digest(expected, path):
    if expected is None:
        if not path.is_file():
            raise ValueError(f"Build the expected local codec artifact {path.name} first")
        expected = hashlib.sha256(path.read_bytes()).hexdigest()
    if not isinstance(expected, str) or not DIGEST.fullmatch(expected):
        raise ValueError("Expected a lowercase codec artifact SHA-256 digest")
    return expected


def _color_check(pid, color):
    if not DIGEST.fullmatch(color):
        raise ValueError("Invalid raw color filter digest")
    # Match the exact regular file, its mapping and successful conversion
    # messages from this process. Retain only numeric counts from the log.
    return fr"""
filter="$work/plugins/libgstvideoconvertscale.so"
test -f "$filter" && test ! -L "$filter" || exit 1
test "$(digest "$filter")" = {color}
inode=$(stat -c %i "$filter")
canonical=$(readlink -f "$filter")
awk -v expected="$canonical" -v ino="$inode" '
    $6 ~ /\/libgstvideoconvertscale[.]so$/ {{
        gsub("^/data/user/0/", "/data/data/", $6)
        gsub("^/data/user/0/", "/data/data/", expected)
        if (NF != 6 || $5 != ino || $6 != expected) bad=1
        else found=1
    }}
    END {{ exit (bad || !found) }}' /proc/{pid}/maps
test -f "$work/video-{pid}.log" && test ! -L "$work/video-{pid}.log" || exit 1
awk -v pid={pid} '
    $2 == pid && /[[:space:]]videoconvertscale[[:space:]]/ {{
        if (/Adreno color conversion unavailable/) failed=1
        if (/raw-color[.]h:[0-9]+:stratos_raw_color:.*Adreno color 3840x2160 NV12 BGRA frames=[1-9][0-9]*$/) ok=1
    }}
    END {{ exit (failed || !ok) }}' "$work/video-{pid}.log"
"""


def _runtime(pid, ticks, profile, env, hashes, device, *, color=None):
    assignment = shlex.join([key + "=" + value for key, value in env.items() if not key.startswith("GST_DEBUG")])
    local = {"stratos", "stratosavaudio"}
    color_check = ""
    if color is not None:
        local.add("videoconvertscale")
        color_check = _color_check(pid, color)
    files = "|".join("libgst" + name + ".so" for name in sorted(local))
    modules = "|".join("libgst" + name + ".so" for name in sorted(PLUGINS - local))
    plugin, audio, audit = hashes
    return device(_guard(pid) + fr"""
test "$ticks" = {ticks}
work={shlex.quote(profile)}
image="$PWD/files/imagefs"
test -d "$work" && test ! -L "$work" || exit 1
test -d "$work/plugins" && test ! -L "$work/plugins" || exit 1
test -d "$work/empty" && test ! -L "$work/empty" || exit 1
empty=$(ls -A "$work/empty")
test -z "$empty"
for entry in "$work/plugins"/*; do
    case "${{entry##*/}}" in
        {files}) test -f "$entry" && test ! -L "$entry" || exit 1 ;;
        {modules})
            actual=$(readlink "$entry")
            target="$image/usr/lib/gstreamer-1.0/${{entry##*/}}"
            test "$(readlink -f "$actual")" = "$(readlink -f "$target")" && test -f "$target" || exit 1 ;;
        *) exit 1 ;;
    esac
done
digest() {{ sha256sum "$1" | cut -d' ' -f1; }}
{color_check}
test "$(digest "$work/plugins/libgststratos.so")" = {plugin}
test "$(digest "$work/plugins/libgststratosavaudio.so")" = {audio}
test -f "$work/audit" && test ! -L "$work/audit" || exit 1
test "$(digest "$work/audit")" = {audit}
test -s "$work/registry.bin" && test ! -L "$work/registry.bin" || exit 1
test -f "$work/video-{pid}.log" && test ! -L "$work/video-{pid}.log" || exit 1
exec 3< "$work/video-{pid}.log"
printf 'plugin_inode=%s\n' "$(stat -c '%i' "$work/plugins/libgststratos.so")"
registry_identity=$(stat -c '%d:%i' "$work/registry.bin")
registry_sha256=$(digest "$work/registry.bin")
printf 'registry_identity=%s\nregistry_sha256=%s\n' "$registry_identity" "$registry_sha256"
printf 'log_identity=%s\n' "$(stat -Lc '%d:%i' /proc/$$/fd/3)"
printf 'log_size=%s\n' "$(stat -Lc '%s' /proc/$$/fd/3)"
printf 'log_head_sha256=%s\n' "$(head -c 128 /proc/$$/fd/3 | sha256sum | cut -d' ' -f1)"
awk '
    $6 ~ /\/libgststratos[.]so$/ {{ print "mapping=" $5 " " $6 " " $7 }}
    $6 ~ /\/libgst(libav|openh264|ffmpeg|av1|dav1d|vpx|theora|xvid|mpeg2dec|de265)[.]so/ {{ unsafe++ }}
    END {{ print "unsafe_maps=" unsafe+0 }}' /proc/{pid}/maps
(
    cd "$work"
    env -i LD_LIBRARY_PATH="$image/usr/lib:/system/lib64" GST_DEBUG=0 GST_REGISTRY_UPDATE=no {assignment} ./audit >/dev/null 2>&1
)
test "$(stat -c '%d:%i' "$work/registry.bin")" = "$registry_identity"
test "$(digest "$work/registry.bin")" = "$registry_sha256"
printf 'strict_audit=1\n'
awk -v pid={pid} '
    $2 == pid {{
        line = tolower($0)
        if (line ~ /avdec_(h26[45]|mpeg[124]video|vp[89]|av1)|openh264dec|vp[89]dec|dav1ddec|c2[.](android|google)[.]avc[.]decoder|omx[.]google[.]h264/) software++
        if ($0 ~ /[[:space:]]stratoscodec[[:space:]]/ && $0 ~ /[[:space:]](WARN|ERROR)[[:space:]]/) errors++
        if (match($0, /gststratos[.]c:[0-9]+:publish:<[A-Za-z0-9_-]+> hardware-output /)) {{
            message=substr($0, RSTART+RLENGTH-length("hardware-output "))
            if (message ~ /^[A-Za-z0-9_. =-]+$/) print "output=" message
            else errors++
        }}
    }}
    END {{ print "software_logs=" software+0; print "codec_errors=" errors+0 }}' <&3
test "$(start_ticks)" = "$ticks"
""")


def _parse_runtime(raw, profile):
    fields = {}
    output = []
    mappings = set()
    for line in raw.decode("ascii").splitlines():
        key, equal, value = line.partition("=")
        if not equal:
            raise ValueError("Invalid hardware codec evidence record")
        if key == "output":
            match = RECORD.fullmatch(value)
            if match is None:
                raise ValueError("Malformed hardware output record")
            output.append(match.groups())
        elif key == "mapping":
            mappings.add(tuple(value.split()))
        elif key not in fields:
            fields[key] = value
        else:
            raise ValueError("Duplicate hardware evidence record")
    needed = {"plugin_inode", "registry_identity", "registry_sha256", "log_identity", "log_size", "log_head_sha256",
              "unsafe_maps", "strict_audit", "software_logs", "codec_errors"}
    if (set(fields) != needed or fields["strict_audit"] != "1" or
            any(not re.fullmatch(r"[0-9]+", fields[key])
                for key in ("plugin_inode", "log_size", "unsafe_maps", "software_logs", "codec_errors")) or
            any(not IDENTITY.fullmatch(fields[key]) for key in ("registry_identity", "log_identity")) or
            any(not DIGEST.fullmatch(fields[key]) for key in ("registry_sha256", "log_head_sha256"))):
        raise ValueError("Private codec runtime evidence is incomplete")
    aliases = {profile, profile.replace("/data/user/0/", "/data/data/"), profile.replace("/data/data/", "/data/user/0/")}
    allowed = {directory + "/plugins/libgststratos.so" for directory in aliases}
    if len(mappings) != 1 or not any(len(mapping) == 2 and mapping[0] == fields["plugin_inode"] and mapping[1] in allowed
                                     for mapping in mappings):
        raise ValueError("The game does not map the exact audited hardware plugin file")

    issues = []
    if any(int(fields[key]) for key in ("unsafe_maps", "software_logs", "codec_errors")):
        issues.append("Runtime showed a software decoder or hardware decoding error")
    good = [event for event in output if event[0] == DECODER and int(event[1]) > 0 and int(event[2]) > 0
            and 0 < int(event[7]) <= int(event[9])]
    if not good or len(good) != len(output):
        issues.append("No valid exclusive Qualcomm hardware output for the selected PID")
    return {"acceptance_issues": issues, "hardware_output_records": len(good),
            "hardware_frames_reported": sum(int(event[7]) for event in good), "decoder": DECODER if good else None,
            "plugin_inode": fields["plugin_inode"], "registry_identity": fields["registry_identity"],
            "registry_sha256": fields["registry_sha256"], "log_identity": fields["log_identity"],
            "log_head_sha256": fields["log_head_sha256"], "log_size": int(fields["log_size"]),
            "strict_registry_audit": True}


def collect_codec_evidence(pid, device, *, expected_plugin_sha256=None, expected_audio_sha256=None,
                           expected_audit_sha256=None, expected_color_sha256=None):
    """Return sanitized evidence for one live game process; never export its full environment or log."""
    try:
        if type(pid) is not int or pid < 1:
            raise ValueError("Expected the Android game PID")
        hashes = (_digest(expected_plugin_sha256, ROOT / "build/gst-stratos/profile/libgststratos.so"),
                  _digest(expected_audio_sha256, ROOT / "build/gst-audio-only/libgststratosavaudio.so"),
                  _digest(expected_audit_sha256, ROOT / "build/gst-audio-only/strict-check"))
        gpu = expected_color_sha256 is not None
        if gpu and not _matches(DIGEST, expected_color_sha256):
            raise ValueError("Invalid raw color filter digest")
        ticks, profile, env = _environment(pid, device, gpu_color=gpu)
        result = _parse_runtime(_runtime(pid, ticks, profile, env, hashes, device,
                                        color=expected_color_sha256), profile)
        if gpu:
            result["gpu_color_sha256"] = expected_color_sha256
        if _environment(pid, device, gpu_color=gpu) != (ticks, profile, env):
            result["acceptance_issues"].append("Game process or codec environment changed during verification")
        return {"verified": not result["acceptance_issues"], "scope": "wine-gstreamer", "pid": pid, "start_ticks": int(ticks),
                "profile": profile.rsplit("/", 1)[-1], "hardware_plugin_sha256": hashes[0],
                "audio_plugin_sha256": hashes[1], "audit_sha256": hashes[2], **result}
    except (OSError, subprocess.SubprocessError):
        return {"verified": False, "acceptance_issues": ["The live private codec process or registry could not be verified"]}
    except ValueError as error:
        return {"verified": False, "acceptance_issues": [str(error)]}


def _positive_int(value):
    return type(value) is int and 0 < value <= (1 << 64) - 1


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _snapshot_issues(evidence, label):
    if not isinstance(evidence, dict):
        return [f"{label}: missing hardware video snapshot"]
    if evidence.get("verified") is not True:
        details = evidence.get("acceptance_issues")
        if isinstance(details, list) and details and all(isinstance(item, str) and item for item in details):
            return [f"{label}: {item}" for item in details]
        return [f"{label}: unverified hardware video snapshot"]

    checks = {
        "acceptance_issues": evidence.get("acceptance_issues") == [],
        "scope": evidence.get("scope") == "wine-gstreamer",
        "pid": _positive_int(evidence.get("pid")),
        "start_ticks": _positive_int(evidence.get("start_ticks")),
        "profile": _matches(PROFILE_NAME, evidence.get("profile")),
        "plugin_inode": _matches(INODE, evidence.get("plugin_inode")),
        "strict_registry_audit": evidence.get("strict_registry_audit") is True,
        "decoder": evidence.get("decoder") == DECODER,
    }
    for key in ("hardware_plugin_sha256", "audio_plugin_sha256", "audit_sha256", "registry_sha256", "log_head_sha256"):
        checks[key] = _matches(DIGEST, evidence.get(key))
    if "gpu_color_sha256" in evidence:
        checks["gpu_color_sha256"] = _matches(DIGEST, evidence.get("gpu_color_sha256"))
    for key in ("registry_identity", "log_identity"):
        checks[key] = _matches(IDENTITY, evidence.get(key))
    for key in ("log_size", "hardware_output_records", "hardware_frames_reported"):
        checks[key] = _positive_int(evidence.get(key))
    invalid = [key for key, valid in checks.items() if not valid]
    if invalid:
        return [f"{label}: invalid hardware video fields: {', '.join(invalid)}"]
    if evidence["log_size"] < 128:
        return [f"{label}: hardware video log is too short to contain the recorded output"]
    if evidence["hardware_frames_reported"] < evidence["hardware_output_records"]:
        return [f"{label}: inconsistent hardware video frame and output record counts"]
    return []


def compare_codec_evidence(before, after, *, expected_pid=None):
    """Return any failures in the hardware evidence at the two sample boundaries."""
    issues = _snapshot_issues(before, "start") + _snapshot_issues(after, "end")
    if issues:
        return issues
    if expected_pid is not None and (not _positive_int(expected_pid) or
                                     before["pid"] != expected_pid or after["pid"] != expected_pid):
        issues.append("Hardware video evidence does not match the measured Android PID")
    keys = ("pid", "start_ticks", "profile", "hardware_plugin_sha256", "audio_plugin_sha256", "audit_sha256",
            "plugin_inode", "registry_identity", "registry_sha256", "log_identity", "log_head_sha256")
    if before.get("gpu_color_sha256") != after.get("gpu_color_sha256"):
        issues.append("Raw color filter changed during measurement")
    if any(before[key] != after[key] for key in keys):
        issues.append("Game process, codec profile, registry or log was replaced during measurement")
    if any(after[key] < before[key] for key in ("log_size", "hardware_output_records", "hardware_frames_reported")):
        issues.append("Hardware output evidence went backwards during measurement")
    return issues


def hardware_video_issues(hardware_video, *, expected_pid):
    """Verify the hardware video snapshots stored with an offline frame sample."""
    if not isinstance(hardware_video, dict):
        return ["metadata hardware_video start and end evidence is required"]
    if not _positive_int(expected_pid):
        return ["metadata hardware_video requires the measured Android PID"]
    return compare_codec_evidence(hardware_video.get("start"), hardware_video.get("end"), expected_pid=expected_pid)
