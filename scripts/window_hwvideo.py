"""Private GStreamer registry for xuser-4 window and Direct sessions."""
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
HEAP_SHA256 = "6363f27a00ca776d82c9d9fdc1a6d939a477fabb3a22fc5c1898279137cdc5c0"


# Populated only after the standalone filter passes on the target device.
COLOR_SHA256 = "3cedef072c42a06455839ec8ae951a9f3506fa8e420cc08ab290c057633ddd31"


def color_filter():
    binary = (ROOT / "build/color-filter/auto/libgstvideoconvertscale.so").read_bytes()
    if (sha(binary) != COLOR_SHA256 or binary[:6] != b"\x7fELF\x02\x01" or binary[18:20] != b"\xb7\x00"
            or not all(marker in binary for marker in (b"Adreno color 3840x2160", b"stratos-gpu-frames",
                                                        b"gst_plugin_videoconvertscale_get_desc"))):
        raise ValueError("Unverified raw GPU color filter")
    return binary


def codec_settings(directory, ranks, *, gpu_color=False, heap_sample=False):
    if not re.fullmatch(r"/data/(?:user/0|data)/com\.winlator\.cmod/files/imagefs/home/xuser-4/hwavc\.[a-zA-Z0-9]{6}", directory):
        raise ValueError("Unexpected hardware video profile path")
    if ranks != RANKS:
        raise ValueError("Invalid automatic decoder selection")
    settings = {
        "STRATOS_CODEC_BINDER": "1",
        "GST_REGISTRY_FORK": "no",
        "GST_PLUGIN_FEATURE_RANK": ranks,
        "GST_DEBUG": "stratoscodec:4,videoconvertscale:4" if gpu_color else "stratoscodec:4",
        "GST_DEBUG_FILE": directory + "/video-%p.log",
        "GST_DEBUG_NO_COLOR": "1",
    }
    if heap_sample:
        settings["STRATOS_HEAP_SAMPLE"] = "1"
    for suffix in ("", "_1_0"):
        settings["GST_PLUGIN_SYSTEM_PATH" + suffix] = directory + "/empty"
        settings["GST_PLUGIN_PATH" + suffix] = directory + "/plugins"
        settings["GST_REGISTRY" + suffix] = directory + "/registry.bin"
    return settings


def render(base, directory, ranks, *, gpu_color=False, heap_sample=False):
    env, = [v for v in base.splitlines() if v.startswith(b"envVars=")]
    if (b"VKD3D_WINDOW_PRESENT=1" not in env[8:].split() or
            b"screenSize=1920x1080" not in base.splitlines() or
            any(key.startswith((b"GST_", b"STRATOS_CODEC_", b"STRATOS_HEAP_")) for key in env[8:].split())):
        raise ValueError("Expected the stock isolated 1080p measurement profile")
    settings = codec_settings(directory, ranks, gpu_color=gpu_color, heap_sample=heap_sample)
    return base.replace(env, env + b" " + " ".join(k+"="+v for k, v in settings.items()).encode(), 1)


def hardware_plugin(conversion_trace=False, *, conversion_meta=False, heap_sample=False, boot_video_freeze=False):
    if conversion_trace and conversion_meta:
        raise ValueError("Choose one video conversion diagnostic")
    if heap_sample and not conversion_meta:
        raise ValueError("Heap sampling requires conversion metadata")
    if boot_video_freeze and (conversion_trace or heap_sample):
        raise ValueError("Boot video freeze cannot combine with conversion tracing or heap sampling")
    folder = ROOT / "build/gst-stratos"
    if conversion_trace:
        folder = ROOT / "build/gst-stratos-review"
    if conversion_meta:
        folder = ROOT / "build/gst-stratos-meta"
    if heap_sample:
        folder = ROOT / "build/gst-stratos-heap"
    if boot_video_freeze:
        folder = ROOT / ("build/gst-stratos-freeze-meta" if conversion_meta else "build/gst-stratos-freeze")
    plugin = (folder / "profile/libgststratos.so").read_bytes()
    if ((b"heap-sample 1 " in plugin) != heap_sample or
            (heap_sample and sha(plugin) != HEAP_SHA256)):
        raise ValueError("Unexpected heap sampling plugin")
    if ((b"raw-conversion stage=" in plugin) != conversion_trace or
            (b"converter-meta in=" in plugin) != conversion_meta):
        raise ValueError("Unexpected video conversion tracing configuration")
    if (b"Cannot share frozen video frame buffer" in plugin) != boot_video_freeze:
        raise ValueError("Unexpected boot video freeze plugin configuration")
    return plugin


def stage_registry(*, conversion_trace=False, conversion_meta=False, gpu_color=False, heap_sample=False,
                   boot_video_freeze=False):
    color = color_filter() if gpu_color else None
    plugin = hardware_plugin(conversion_trace, conversion_meta=conversion_meta, heap_sample=heap_sample,
                             boot_video_freeze=boot_video_freeze)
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
    modules = MODULES.split()
    check_color = ""
    if color is not None:
        modules.remove("videoconvertscale")
        target = "plugins/libgstvideoconvertscale.so"
        stage(work + "/" + target, color)
        check_color = f'''test -f {target} && test ! -L {target} || exit 1
test "$(sha256sum {target} | cut -d' ' -f1)" = {sha(color)}'''
    result = private(f"""
image=$PWD/files/imagefs
cd {work}
test "$(sha256sum plugins/libgststratos.so | cut -d' ' -f1)" = {sha(plugin)}
test "$(sha256sum plugins/libgststratosavaudio.so | cut -d' ' -f1)" = {sha(audio)}
test "$(sha256sum audit | cut -d' ' -f1)" = {sha(audit)}
chmod 700 audit
{check_color}
for m in {" ".join(modules)}; do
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
    return directory, ranks, sha(plugin)


def prepare(base, *, conversion_trace=False, conversion_meta=False, gpu_color=False, heap_sample=False,
            boot_video_freeze=False):
    directory, ranks, digest = stage_registry(
        conversion_trace=conversion_trace, conversion_meta=conversion_meta, gpu_color=gpu_color,
        heap_sample=heap_sample, boot_video_freeze=boot_video_freeze)
    entry = render(base, directory, ranks, gpu_color=gpu_color, heap_sample=heap_sample)
    parent = directory.rsplit("/", 1)[-1]
    name = "StratosHW" + parent.split(".")[1]
    path = DESKTOP + name + ".desktop"
    stage(path, entry)
    print("Private hardware video profile", parent, "plugin", digest, flush=True)
    return path, name
