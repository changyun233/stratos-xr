package com.winlator.cmod.xserver;

import android.opengl.GLES20;
import android.util.SparseBooleanArray;

import com.winlator.cmod.renderer.GPUImage;
import com.winlator.cmod.renderer.Texture;
import com.winlator.cmod.xconnector.XInputStream;
import com.winlator.cmod.xconnector.XOutputStream;
import com.winlator.cmod.xserver.events.PresentCompleteNotify;
import com.winlator.cmod.xserver.events.PresentIdleNotify;
import com.winlator.cmod.xserver.extensions.PresentExtension;
import com.winlator.cmod.xserver.extensions.SyncExtension;

import java.nio.ByteBuffer;
import java.util.Arrays;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public final class WindowPresentStatsTest {
    private static final int FLIP = 2;
    private static final int COPY = 3;
    private static final int COPY_OFFSET = 4;
    private static final int COPY_WIDTH = 5;
    private static final int COPY_HEIGHT = 6;
    private static final int COPY_SRC = 7;
    private static final int COPY_DST = 8;
    private static final int COPY_PITCH_ONLY = 9;
    private static final int SRC_MIN = 10, SRC_MAX = 11, DST_MIN = 12, DST_MAX = 13;
    private static final int FENCE_BASE = 14;
    private static final int FENCE_NS = 21, FENCE_MAX_NS = 22, COPY_NS = 23, COPY_MAX_NS = 24;
    private static final int GL_FRAMES = 25, GL_DRAWS = 26, GL_UPLOADS = 27, GL_NS = 28;
    private static final int COLUMN_COUNT = 30;
    private static final short HEIGHT = 1080;

    public static void main(String[] args) throws Exception {
        testPresentAndFence();
        testTexture();
        testConcurrentSnapshot();
        testPeriodicOutput();
        System.out.println("PASS: patched Present/SYNC branches, CPU texture uploads, concurrent numeric snapshots and reporter");
    }

    private static void testPresentAndFence() throws Exception {
        WindowPresentStats stats = new WindowPresentStats();
        SyncExtension sync = new SyncExtension();
        PresentExtension present = new PresentExtension();
        XServer server = new XServer(stats, sync);
        Drawable target = gpuDrawable(1920);
        server.windowManager.window = new Window(target);
        XClient client = new XClient(server);
        XOutputStream output = new XOutputStream();

        client.opcode = 3; // SelectInput
        present.handleRequest(client, new XInputStream(10, 1, 3), output);
        createFence(sync, client, 5, true);
        createFence(sync, client, 6, false);
        createFence(sync, client, 7, false);
        createFence(sync, client, 8, false);

        Drawable src = gpuDrawable(1920);
        request(present, client, 10, src, 0, 0, 0);
        check(target.getTexture() == src.getTexture() && target.changes == 1 && target.copies == 0,
                "FLIP aliases and triggers notification");
        same(client.events.size(), 1, "Idle is deferred");
        check(((PresentCompleteNotify)client.events.get(0)).mode() == PresentExtension.Mode.FLIP, "FLIP Complete");

        request(present, client, 11, gpuDrawable(1920), 0, 0, 5);
        same(((PresentIdleNotify)client.events.get(2)).serial(), 10, "previous pixmap idle after the next FLIP");

        Drawable padded = gpuDrawable(2048);
        padded.presentStatsDri3Width = 1920;
        SparseBooleanArray.onUnready = () -> sync.setTriggered(6);
        request(present, client, 12, padded, 0, 0, 6);
        same(target.copies, 1, "padded width uses CPU fallback");
        check(((PresentCompleteNotify)client.events.get(4)).mode() == PresentExtension.Mode.COPY, "COPY Complete");

        request(present, client, 13, gpuDrawable(1920), 0, 0, 7); // timeout
        Thread.currentThread().interrupt();
        request(present, client, 14, gpuDrawable(1920), 0, 0, 8);
        check(Thread.interrupted(), "interrupt is preserved by existing Present behavior");
        request(present, client, 15, gpuDrawable(1920), 0, 0, 9); // unknown

        target.setTexture(new Texture());
        request(present, client, 16, new Drawable(1024, 800, new Texture()), 2, 3, 0);
        same(target.copies, 2, "non-GPU and nonmatching frame uses CPU fallback");

        XServer noSync = new XServer(stats, null);
        noSync.windowManager.window = new Window(gpuDrawable(1920));
        request(new PresentExtension(), new XClient(noSync), 17, gpuDrawable(1920), 0, 0, 2);

        server.windowManager.window = new Window(new Drawable(800, 600, new Texture()));
        request(present, client, 18, new Drawable(800, 600, new Texture()), 0, 0, 0);

        XServer disabled = new XServer(null, sync);
        Drawable disabledTarget = new Drawable(1920, 1080, new Texture());
        disabled.windowManager.window = new Window(disabledTarget);
        request(new PresentExtension(), new XClient(disabled), 19, new Drawable(1920, 1080, new Texture()), 0, 0, 0);
        same(disabledTarget.copies, 1, "disabled recording preserves COPY");

        long[] values = row(stats.snapshot());
        same(values[FLIP], 6, "FLIP count");
        same(values[COPY], 2, "COPY count");
        same(values[COPY_OFFSET], 1, "COPY offset");
        same(values[COPY_WIDTH], 2, "COPY width");
        same(values[COPY_HEIGHT], 1, "COPY height");
        same(values[COPY_SRC], 1, "COPY source");
        same(values[COPY_DST], 1, "COPY target");
        same(values[COPY_PITCH_ONLY], 1, "COPY pitch-only hypothesis");
        same(values[SRC_MIN], 1024, "min src stride");
        same(values[SRC_MAX], 2048, "max src stride");
        same(values[DST_MIN], 1920, "min dst stride");
        same(values[DST_MAX], 1920, "max dst stride");
        for (int i = 0; i < 7; i++) same(values[FENCE_BASE+i], i == 1 ? 2 : 1, "fence bucket " + i);
        check(values[FENCE_NS] >= values[FENCE_MAX_NS] && values[FENCE_MAX_NS] > 0, "measured fence time");
        check(values[COPY_NS] >= values[COPY_MAX_NS] && values[COPY_MAX_NS] > 0, "measured COPY time");
        same(values[GL_FRAMES], 0, "Present does not report a GL callback");
        check(!WindowPresentStats.isTarget(1920, 1079) && !WindowPresentStats.isTarget(2048, 1080), "exact target size");

        check(sync.awaitFenceById(0, 33), "legacy none");
        check(sync.awaitFenceById(5, 33), "legacy ready");
        check(sync.awaitFenceById(9, 33), "legacy unknown");
        check(!sync.awaitFenceById(7, 0), "legacy timeout");
    }

    private static void testTexture() {
        Texture texture = new Texture();
        Drawable drawable = new Drawable(1920, 1080, texture);
        check(!texture.updateFromDrawable(drawable), "null CPU buffer has no upload");
        drawable.setData(ByteBuffer.allocateDirect(1));
        check(texture.updateFromDrawable(drawable), "initial glTexImage2D");
        check(texture.updateFromDrawable(drawable), "existing initial pending glTexSubImage2D");
        check(!texture.updateFromDrawable(drawable), "clean texture has no upload");
        texture.setNeedsUpdate(true);
        check(texture.updateFromDrawable(drawable), "dirty texture submits glTexSubImage2D");
        same(GLES20.images, 1, "real CPU image upload call");
        same(GLES20.subImages, 2, "real CPU subimage upload calls");
        Drawable gpu = gpuDrawable(1920);
        check(!gpu.getTexture().updateFromDrawable(gpu), "GPUImage binding has no CPU upload");
        same(GLES20.images + GLES20.subImages, 3, "EGLImage adds no ByteBuffer upload");
    }

    private static void testConcurrentSnapshot() throws Exception {
        WindowPresentStats stats = new WindowPresentStats();
        final int n = 25000;
        Thread x11 = new Thread(() -> {
            for (int i = 0; i < n; i++) {
                stats.recordPresent(true, false, false, false, true, true, 1920,
                        1920, 1920, WindowPresentStats.FENCE_NONE, 2, 0);
            }
        });
        Thread gl = new Thread(() -> {
            for (int i = 0; i < n; i++) stats.recordGl(2, 1, 5);
        });
        x11.start();
        gl.start();
        while (x11.isAlive() || gl.isAlive()) {
            String read = stats.snapshot();
            if (read == null) continue;
            long[] values = row(read);
            same(values[FLIP], values[FENCE_BASE + WindowPresentStats.FENCE_NONE], "coherent Present lane");
            same(values[GL_FRAMES] * 2, values[GL_DRAWS], "coherent GL draw lane");
            same(values[GL_FRAMES], values[GL_UPLOADS], "coherent GL upload lane");
        }
        x11.join();
        gl.join();
        long[] values = row(stats.snapshot());
        same(values[FLIP], n, "no dropped writer updates");
        same(values[FENCE_NS], n * 2L, "sum fence ns");
        same(values[FENCE_MAX_NS], 2, "max fence ns");
        same(values[GL_FRAMES], n, "GL frames");
        same(values[GL_DRAWS], n * 2L, "GL draw count");
        same(values[GL_UPLOADS], n, "GL upload count");
        same(values[GL_NS], n * 5L, "sum GL callback ns");
    }

    private static void testPeriodicOutput() throws Exception {
        CountDownLatch published = new CountDownLatch(1);
        try (WindowPresentStats stats = new WindowPresentStats()) {
            stats.start(line -> {
                check(Thread.currentThread().getName().equals("WindowPresentStats"), "reporter owns I/O");
                same(row(line)[GL_FRAMES], 1, "periodic snapshot");
                published.countDown();
            });
            stats.recordGl(1, 0, 100);
            check(published.await(7, TimeUnit.SECONDS), "low frequency reporter publishes");
        }
    }

    private static Drawable gpuDrawable(int width) {
        return new Drawable(width, HEIGHT, new GPUImage((short)width, HEIGHT));
    }

    private static void createFence(SyncExtension sync, XClient client, int id, boolean ready) throws Exception {
        client.opcode = 14;
        sync.handleRequest(client, new XInputStream(id, ready ? 1 : 0), new XOutputStream());
    }

    private static void request(PresentExtension present, XClient client, int serial,
                                Drawable src, int x, int y, int waitFence) throws Exception {
        client.opcode = 1;
        client.xServer.pixmapManager.pixmaps.put(serial, new Pixmap(src));
        present.handleRequest(client, new XInputStream(1, serial, serial, x, y, waitFence, 0), new XOutputStream());
    }

    private static long[] row(String value) {
        check(value != null && value.matches("[0-9]+(,-?[0-9]+){29}"), "numeric CSV v1 " + value);
        long[] result = Arrays.stream(value.split(",")).mapToLong(Long::parseLong).toArray();
        same(result.length, COLUMN_COUNT, "schema width");
        same(result[0], 1, "schema version");
        return result;
    }

    private static void same(long got, long expected, String message) {
        check(got == expected, message + ": expected " + expected + ", got " + got);
    }

    private static void check(boolean success, String message) {
        if (!success) throw new AssertionError(message);
    }
}
