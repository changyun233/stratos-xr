#!/usr/bin/env python3
"""Apply the lab patch to copied sources, then exercise real Present/SYNC/Texture code with host stubs."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
ROOT = PROJECT / "external" / "WinlatorXR"
PATCHES = PROJECT / "patches" / "winlatorxr"
BASE = [PATCHES / (name + ".patch") for name in ("space-pro", "pico-ime", "pico-window", "fex-profile")]
PATCH = PATCHES / "window-observe.patch"
CRLF_BASE = (
    "app/src/main/AndroidManifest.xml",
    "app/src/main/java/com/winlator/cmod/MainActivity.java",
    "app/src/main/java/com/winlator/cmod/ShortcutsFragment.java",
    "app/src/main/java/com/winlator/cmod/widget/TouchpadView.java",
)
STUBS = {
    "android/util/SparseArray.java": """
        package android.util;
        import java.util.LinkedHashMap;
        public class SparseArray<T> {
            private final LinkedHashMap<Integer,T> values = new LinkedHashMap<>();
            public int size() { return values.size(); }
            public T get(int id) { return values.get(id); }
            public T valueAt(int i) { return values.values().stream().skip(i).findFirst().orElseThrow(); }
            public void put(int id, T v) { values.put(id,v); }
            public void remove(int id) { values.remove(id); }
        }
    """,
    "android/util/SparseBooleanArray.java": """
        package android.util;
        import java.util.TreeMap;
        public class SparseBooleanArray {
            public static Runnable onUnready;
            private final TreeMap<Integer,Boolean> values = new TreeMap<>();
            public int indexOfKey(int id) { return values.containsKey(id) ? id : -1; }
            public boolean valueAt(int index) {
                boolean result = values.get(index);
                if (!result && onUnready != null) {
                    Runnable action = onUnready;
                    onUnready = null;
                    action.run();
                }
                return result;
            }
            public boolean get(int id) { return values.getOrDefault(id,false); }
            public void put(int id,boolean v) { values.put(id,v); }
            public void delete(int id) { values.remove(id); }
        }
    """,
    "androidx/annotation/Keep.java": "package androidx.annotation; public @interface Keep {}",
    "android/opengl/GLES11Ext.java": "package android.opengl; public class GLES11Ext { public static final int GL_BGRA=0; }",
    "android/opengl/GLES20.java": """
        package android.opengl;
        import java.nio.Buffer;
        public class GLES20 {
            public static final int GL_CLAMP_TO_EDGE=0, GL_LINEAR=0, GL_FRAMEBUFFER=0, GL_TEXTURE0=0,
                GL_UNPACK_ALIGNMENT=0, GL_TEXTURE_2D=0, GL_UNSIGNED_BYTE=0, GL_TEXTURE_WRAP_S=0,
                GL_TEXTURE_WRAP_T=0, GL_TEXTURE_MAG_FILTER=0, GL_TEXTURE_MIN_FILTER=0, GL_RGBA=0;
            public static int images, subImages;
            public static void glGenTextures(int n,int[] ids,int offset) { ids[offset]=1; }
            public static void glActiveTexture(int... a) {}
            public static void glPixelStorei(int... a) {}
            public static void glBindTexture(int... a) {}
            public static void glTexParameteri(int... a) {}
            public static void glBindFramebuffer(int... a) {}
            public static void glCopyTexImage2D(int... a) {}
            public static void glDeleteTextures(int n,int[] ids,int offset) {}
            public static void glTexImage2D(int target,int level,int internal,int w,int h,int border,int f,int t,Buffer data) {
                if (data != null) images++;
            }
            public static void glTexSubImage2D(int target,int level,int x,int y,int w,int h,int f,int t,Buffer data) {
                if (data != null) subImages++;
            }
        }
    """,
    "com/winlator/xr/XrActivity.java": """
        package com.winlator.xr;
        public class XrActivity {
            public static boolean isEnabled(Object context) { return false; }
            public static XrActivity getInstance() { throw new AssertionError(); }
            public void bindFramebuffer() {}
        }
    """,
    "com/winlator/cmod/xconnector/XInputStream.java": """
        package com.winlator.cmod.xconnector;
        public class XInputStream {
            private final int[] values;
            private int pos;
            public XInputStream(int... values) { this.values=values; }
            public int readInt() { return values[pos++]; }
            public short readShort() { return (short)readInt(); }
            public byte readByte() { return (byte)readInt(); }
            public void skip(int bytes) {}
        }
    """,
    "com/winlator/cmod/xconnector/XOutputStream.java": """
        package com.winlator.cmod.xconnector;
        public class XOutputStream {
            public XStreamLock lock() { return new XStreamLock(); }
            public void writeByte(int n) {}
            public void writeShort(int n) {}
            public void writeInt(int n) {}
            public void writePad(int n) {}
        }
    """,
    "com/winlator/cmod/xconnector/XStreamLock.java": """
        package com.winlator.cmod.xconnector;
        public class XStreamLock implements AutoCloseable { public void close() {} }
    """,
    "com/winlator/cmod/xserver/XClient.java": """
        package com.winlator.cmod.xserver;
        import java.util.ArrayList;
        public class XClient {
            public final XServer xServer;
            public final ArrayList<Object> events = new ArrayList<>();
            public int opcode;
            public XClient(XServer server) { xServer=server; }
            public int getRequestData() { return opcode; }
            public int getRemainingRequestLength() { return 0; }
            public int getSequenceNumber() { return 0; }
            public void sendEvent(Object event) { events.add(event); }
        }
    """,
    "com/winlator/cmod/xserver/XClientRequestHandler.java": """
        package com.winlator.cmod.xserver;
        public class XClientRequestHandler { public static final int RESPONSE_CODE_SUCCESS=0; }
    """,
    "com/winlator/cmod/xserver/XServer.java": """
        package com.winlator.cmod.xserver;
        import java.util.HashMap;
        import com.winlator.cmod.renderer.Texture;
        import com.winlator.cmod.xserver.extensions.SyncExtension;
        public class XServer {
            public final WindowPresentStats presentStats;
            public final WindowManager windowManager = new WindowManager();
            public final PixmapManager pixmapManager = new PixmapManager();
            public final DrawableManager drawableManager = new DrawableManager();
            public final SyncExtension sync;
            public XServer(WindowPresentStats stats, SyncExtension sync) {
                presentStats=stats;
                this.sync=sync;
            }
            public SyncExtension getExtension(byte opcode) { return sync; }
            public enum Lockable { WINDOW_MANAGER, PIXMAP_MANAGER, DRAWABLE_MANAGER }
            public XLock lock(Lockable... lock) { return new XLock(); }
            public Renderer getRenderer() { throw new AssertionError(); }
            public static class WindowManager {
                public Window window;
                public Window getWindow(int id) { return window; }
            }
            public static class PixmapManager {
                public final HashMap<Integer,Pixmap> pixmaps = new HashMap<>();
                public Pixmap getPixmap(int id) { return pixmaps.get(id); }
            }
            public static class DrawableManager {
                public boolean isPixmapTexture(Drawable d, Texture t) { return false; }
            }
            public static class Renderer {
                public final View xServerView = new View();
            }
            public static class View {
                public void queueEvent(Runnable task) { throw new AssertionError(); }
            }
        }
    """,
    "com/winlator/cmod/xserver/XLock.java": """
        package com.winlator.cmod.xserver;
        public class XLock implements AutoCloseable { public void close() {} }
    """,
    "com/winlator/cmod/xserver/Bitmask.java": """
        package com.winlator.cmod.xserver;
        public class Bitmask {
            private final int bits;
            public Bitmask(int bits) { this.bits=bits; }
            public boolean isEmpty() { return bits==0; }
            public boolean isSet(int bit) { return (bit & bits)!=0; }
        }
    """,
    "com/winlator/cmod/xserver/Drawable.java": """
        package com.winlator.cmod.xserver;
        import com.winlator.cmod.renderer.GPUImage;
        import com.winlator.cmod.renderer.Texture;
        import java.nio.ByteBuffer;
        public class Drawable {
            public final short width, height;
            public final Object renderLock = new Object();
            public final Visual visual = new Visual();
            public short presentStatsDri3Width;
            public int copies, changes;
            private Texture texture;
            private ByteBuffer data;
            public Drawable(int width,int height,Texture texture) {
                this.width=(short)width; this.height=(short)height; this.texture=texture;
            }
            public static class Visual { public final int depth=24; }
            public Texture getTexture() { return texture; }
            public void setTexture(Texture t) { texture=t; }
            public int getStride() { return texture instanceof GPUImage ? ((GPUImage)texture).getStride() : width; }
            public Runnable getOnDrawListener() { return () -> changes++; }
            public void copyArea(short sx,short sy,short dx,short dy,short w,short h,Drawable source) { copies++; }
            public ByteBuffer getData() { return data; }
            public void setData(ByteBuffer buffer) { data=buffer; }
        }
    """,
    "com/winlator/cmod/xserver/Window.java": """
        package com.winlator.cmod.xserver;
        public class Window {
            private final Drawable content;
            public Window(Drawable content) { this.content=content; }
            public Drawable getContent() { return content; }
        }
    """,
    "com/winlator/cmod/xserver/Pixmap.java": """
        package com.winlator.cmod.xserver;
        public class Pixmap {
            public final Drawable drawable;
            public Pixmap(Drawable d) { drawable=d; }
        }
    """,
    "com/winlator/cmod/xserver/events/PresentIdleNotify.java": """
        package com.winlator.cmod.xserver.events;
        import com.winlator.cmod.xserver.*;
        public record PresentIdleNotify(int id, Window window, Pixmap pixmap, int serial, int fence) {
            public static int getEventMask() { return 1; }
        }
    """,
    "com/winlator/cmod/xserver/events/PresentCompleteNotify.java": """
        package com.winlator.cmod.xserver.events;
        import com.winlator.cmod.xserver.Window;
        import com.winlator.cmod.xserver.extensions.PresentExtension.*;
        public record PresentCompleteNotify(int id, Window window, int serial, Kind kind, Mode mode, long ust, long msc) {
            public static int getEventMask() { return 2; }
        }
    """,
    "com/winlator/cmod/xserver/errors/XRequestError.java": """
        package com.winlator.cmod.xserver.errors;
        public class XRequestError extends Exception {}
    """,
}
for error in ("BadFence", "BadIdChoice", "BadImplementation", "BadMatch", "BadPixmap", "BadWindow"):
    STUBS[f"com/winlator/cmod/xserver/errors/{error}.java"] = f"""
        package com.winlator.cmod.xserver.errors;
        public class {error} extends XRequestError {{ public {error}(int... args) {{}} }}
    """

NATIVE_STUB = """
#include <jni.h>

static char fake_mapping[1];

JNIEXPORT jlong JNICALL Java_com_winlator_cmod_renderer_GPUImage_createHardwareBuffer(
    JNIEnv *env, jobject self, jshort width, jshort height)
{
    jclass type = (*env)->GetObjectClass(env, self);
    jmethodID set_stride = (*env)->GetMethodID(env, type, "setStride", "(S)V");
    (*env)->CallVoidMethod(env, self, set_stride, width);
    return 1;
}

JNIEXPORT jobject JNICALL Java_com_winlator_cmod_renderer_GPUImage_lockHardwareBuffer(
    JNIEnv *env, jobject self, jlong handle)
{
    return (*env)->NewDirectByteBuffer(env, fake_mapping, sizeof fake_mapping);
}

JNIEXPORT jlong JNICALL Java_com_winlator_cmod_renderer_GPUImage_createImageKHR(
    JNIEnv *env, jobject self, jlong handle, jint texture)
{
    return 1;
}
"""


def run(argv, **kwargs):
    subprocess.run(argv, check=True, **kwargs)


def put(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)


def paths(patch):
    return {Path(os.fsdecode(name))
            for name in re.findall(rb"^\+\+\+ b/(\S+)$", patch.read_bytes(), re.M)}


def normalize(path):
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))


def apply(patch, work, dry_run=False):
    args = ["patch", "--batch", "--forward", "--fuzz=0", "--no-backup-if-mismatch", "-p1"]
    if dry_run:
        args.append("--dry-run")
    with patch.open("rb") as content:
        run(args, stdin=content, cwd=work)


def test():
    with tempfile.TemporaryDirectory(prefix="window-observe-test-") as scratch:
        work = Path(scratch)
        rels = set().union(*(paths(patch) for patch in (*BASE, PATCH)))
        for rel in sorted(rels):
            if rel.is_absolute() or ".." in rel.parts or not rel.is_relative_to("app/src/main"):
                raise ValueError(f"Unexpected patch path {rel}")
            if (ROOT / rel).is_file():
                (work / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, work / rel)
        for rel in CRLF_BASE:
            normalize(work / rel)
        for patch in BASE:
            apply(patch, work)
        for rel in paths(PATCH):
            if (work / rel).exists():
                normalize(work / rel)
        apply(PATCH, work, dry_run=True)
        apply(PATCH, work)

        java_root = Path(shutil.which("javac")).resolve().parents[1]
        put(work / "gpu-stub.c", NATIVE_STUB)
        run(["cc", "-shared", "-fPIC", "-I", str(java_root / "include"), "-I",
             str(java_root / "include/linux"), "-o", str(work / "libwinlator.so"), str(work / "gpu-stub.c")])
        for name, contents in STUBS.items():
            put(work / "stubs" / name, contents)
        actual = work / "app/src/main/java/com/winlator/cmod"
        sources = [
            actual / "renderer" / f"{name}.java" for name in ("Texture", "GPUImage")
        ] + [
            actual / "xserver/extensions" / f"{name}.java" for name in ("PresentExtension", "SyncExtension")
        ] + [
            actual / "xserver/WindowPresentStats.java",
            ROOT / "app/src/main/java/com/winlator/cmod/xserver/extensions/Extension.java",
            HERE / "WindowPresentStatsTest.java",
        ]
        run(["javac", "--release", "17", "-d", str(work / "classes"),
             *sources, *sorted((work / "stubs").rglob("*.java"))])
        run(["java", f"-Djava.library.path={work}", "-cp", str(work / "classes"),
             "com.winlator.cmod.xserver.WindowPresentStatsTest"])


if __name__ == "__main__":
    test()
