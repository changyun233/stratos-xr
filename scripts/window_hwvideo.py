"""Private GStreamer registry for the xuser-4 1080p game process."""
import re

if __package__:
    from .window_fex import HOME, DESKTOP, ROOT, private, sha, stage
else:
    from window_fex import HOME, DESKTOP, ROOT, private, sha, stage


# Expose the separate audio-only module. Never put stock libav or OpenH264
# in the private path, even with rank zero (explicit creation ignores rank).
RANKS = "stratosh264dec:512,avdec_wmav1:512,avdec_wmav2:512,avdec_wmapro:512"
MODULES = ("coreelements app typefindfunctions videoparsersbad videoconvertscale "
           "playback isomp4 debug deinterlace videofilter asf audioconvert "
           "audioresample audioparsers volume wavparse ogg vorbis opus mpg123 flac "
           "videobox videocrop videorate audiomixer alsa ximagesink")
AREA = re.compile(r"hwavc\.[a-zA-Z0-9]{6}")


def render(base, directory, ranks):
    if not re.fullmatch(r"/data/(?:user/0|data)/com\.winlator\.cmod/files/imagefs/home/xuser-4/hwavc\.[a-zA-Z0-9]{6}", directory):
        raise ValueError("Unexpected hardware video profile path")
    if ranks != RANKS:
        raise ValueError("Invalid automatic decoder selection")
    env, = [v for v in base.splitlines() if v.startswith(b"envVars=")]
    if (b"VKD3D_WINDOW_PRESENT=1" not in env[8:].split() or
            b"screenSize=1920x1080" not in base.splitlines() or
            any(key.startswith((b"GST_", b"STRATOS_CODEC_")) for key in env[8:].split())):
        raise ValueError("Expected the stock isolated 1080p measurement profile")
    settings = {
        "STRATOS_CODEC_BINDER": "1",
        "GST_REGISTRY_FORK": "no",
        "GST_PLUGIN_FEATURE_RANK": ranks,
        "GST_DEBUG": "stratoscodec:4",
        "GST_DEBUG_FILE": directory + "/video-%p.log",
        "GST_DEBUG_NO_COLOR": "1",
    }
    for suffix in ("", "_1_0"):
        settings["GST_PLUGIN_SYSTEM_PATH" + suffix] = directory + "/empty"
        settings["GST_PLUGIN_PATH" + suffix] = directory + "/plugins"
        settings["GST_REGISTRY" + suffix] = directory + "/registry.bin"
    return base.replace(env, env + b" " + " ".join(k+"="+v for k, v in settings.items()).encode(), 1)


def hardware_plugin(conversion_trace=False, *, conversion_meta=False):
    if conversion_trace and conversion_meta:
        raise ValueError("Choose one video conversion diagnostic")
    folder = ROOT / "build/gst-stratos"
    if conversion_trace:
        folder = ROOT / "build/gst-stratos-review"
    if conversion_meta:
        folder = ROOT / "build/gst-stratos-meta"
    plugin = (folder / "profile/libgststratos.so").read_bytes()
    if ((b"raw-conversion stage=" in plugin) != conversion_trace or
            (b"converter-meta in=" in plugin) != conversion_meta):
        raise ValueError("Unexpected video conversion tracing configuration")
    return plugin


def prepare(base, *, conversion_trace=False, conversion_meta=False):
    plugin = hardware_plugin(conversion_trace, conversion_meta=conversion_meta)
    audio_dir = ROOT / "build/gst-audio-only"
    audio = (audio_dir / "libgststratosavaudio.so").read_bytes()
    audit = (audio_dir / "strict-check").read_bytes()
    for binary in (plugin, audio, audit):
        if binary[:6] != b"\x7fELF\x02\x01" or binary[18:20] != b"\xb7\x00":
            raise ValueError("Expected a 64-bit Bionic ARM build")
    parent = private(f"cd {HOME}; mktemp -d hwavc.XXXXXX").decode().strip()
    if not AREA.fullmatch(parent):
        raise ValueError("Invalid temporary directory")
    work = f"{HOME}/{parent}"
    private(f"mkdir {work}/plugins {work}/empty")
    stage(work + "/plugins/libgststratos.so", plugin)
    stage(work + "/plugins/libgststratosavaudio.so", audio)
    stage(work + "/audit", audit)
    result = private(f"""
image=$PWD/files/imagefs
cd {work}
test "$(sha256sum plugins/libgststratos.so | cut -d' ' -f1)" = {sha(plugin)}
test "$(sha256sum plugins/libgststratosavaudio.so | cut -d' ' -f1)" = {sha(audio)}
test "$(sha256sum audit | cut -d' ' -f1)" = {sha(audit)}
chmod 700 audit
for m in {MODULES}; do
    f="$image/usr/lib/gstreamer-1.0/libgst$m.so"
    test -f "$f"
    ln -s "$f" plugins/
done
export LD_LIBRARY_PATH="$image/usr/lib:/system/lib64" HOME="$image/home/xuser-4"
export GST_PLUGIN_SYSTEM_PATH="$PWD/empty" GST_PLUGIN_SYSTEM_PATH_1_0="$PWD/empty"
export GST_PLUGIN_PATH="$PWD/plugins" GST_PLUGIN_PATH_1_0="$PWD/plugins"
export GST_REGISTRY="$PWD/registry.bin" GST_REGISTRY_1_0="$PWD/registry.bin" GST_REGISTRY_FORK=no
export GST_PLUGIN_FEATURE_RANK={RANKS}
./audit
pwd
echo "$GST_PLUGIN_FEATURE_RANK"
""").decode("ascii").splitlines()
    directory, ranks = result
    entry = render(base, directory, ranks)
    name = "StratosHW" + parent.split(".")[1]
    path = DESKTOP + name + ".desktop"
    stage(path, entry)
    print("Private hardware video profile", parent, "plugin", sha(plugin), flush=True)
    return path, name
