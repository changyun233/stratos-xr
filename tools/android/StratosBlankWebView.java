package com.winlator.xr;

import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.util.Log;
import android.view.View;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.StandardCopyOption;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** One offscreen about:blank surface. The guest cannot specify content or a URL. */
final class StratosBlankWebView {
    private static final String TAG = "StratosWebView";
    private static final Pattern COMMAND = Pattern.compile(
            "([0-9]{1,20}) ([A-Z]{1,16}) ([0-9]{1,9}) ([0-9]{1,9})\\r?\\n?");
    private static final String BLANK = "about:blank";
    private final XrActivity activity;
    private final File directory;
    private final HandlerThread thread = new HandlerThread(TAG);
    private final Handler worker;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private volatile boolean closed;
    private String lastSequence;
    // The following fields are confined to the UI thread.
    private static boolean suffixSet;
    private boolean initialized;
    private WebView view;
    private Runnable timeout;

    static StratosBlankWebView start(XrActivity activity) {
        if (activity.container == null || activity.container.id != 4 || activity.isFinishing()
                || Build.VERSION.SDK_INT < 28) return null;
        File directory = new File(activity.getFilesDir(),
                "imagefs/home/xuser-4/.wine/drive_c/stratos-xr/vr/direct");
        if (!enabled(directory)) return null;
        return new StratosBlankWebView(activity, directory);
    }

    private static boolean enabled(File directory) {
        return Files.isRegularFile(new File(directory, "webview.enabled").toPath(),
                LinkOption.NOFOLLOW_LINKS);
    }

    private StratosBlankWebView(XrActivity activity, File directory) {
        this.activity = activity;
        this.directory = directory;
        thread.start();
        worker = new Handler(thread.getLooper());
        worker.post(this::poll);
        Log.i(TAG, "Blank WebView commands enabled");
    }

    private void poll() {
        if (closed) return;
        if (!enabled(directory)) {
            ui.post(this::close);
            return;
        }
        File cmd = new File(directory, "webview.cmd");
        try {
            if (Files.isRegularFile(cmd.toPath(), LinkOption.NOFOLLOW_LINKS) && cmd.length() <= 96) {
                Matcher m = COMMAND.matcher(new String(Files.readAllBytes(cmd.toPath()), StandardCharsets.US_ASCII));
                if (m.matches() && !m.group(1).equals(lastSequence)) {
                    String sequence = m.group(1), verb = m.group(2);
                    int width = Integer.parseInt(m.group(3)), height = Integer.parseInt(m.group(4));
                    ui.post(() -> execute(sequence, verb, width, height));
                    return; // Resume polling only after this command completes.
                }
            }
        } catch (IOException ignored) {
            // A command may disappear when the Wine process ends.
        }
        worker.postDelayed(this::poll, 100);
    }

    private void reply(String sequence, boolean success) {
        if (closed) return;
        if (timeout != null) ui.removeCallbacks(timeout);
        timeout = null;
        worker.post(() -> {
            if (closed || !enabled(directory)) {
                ui.post(this::close);
                return;
            }
            try {
                File temp = File.createTempFile("webview.", ".tmp", directory);
                try {
                    String line = sequence + (success ? " OK\n" : " ERROR\n");
                    Files.write(temp.toPath(), line.getBytes(StandardCharsets.US_ASCII));
                    Files.move(temp.toPath(), new File(directory, "webview.ack").toPath(),
                            StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
                    lastSequence = sequence;
                } finally {
                    temp.delete();
                }
            } catch (IOException e) {
                Log.w(TAG, "Cannot write WebView acknowledgement");
                worker.postDelayed(() -> ui.post(() -> reply(sequence, success)), 100);
                return;
            }
            worker.postDelayed(this::poll, 100);
        });
    }

    private void execute(String sequence, String verb, int width, int height) {
        if (closed) return;
        try {
            switch (verb) {
                case "INIT":
                    if (!suffixSet) {
                        WebView.setDataDirectorySuffix("stratos_blank_xr");
                        suffixSet = true;
                    }
                    initialized = WebView.getCurrentWebViewPackage() != null;
                    reply(sequence, initialized);
                    return;
                case "CREATE":
                    if (!initialized || width > 8192 || height > 8192) break;
                    remove();
                    view = new WebView(activity);
                    WebSettings settings = view.getSettings();
                    settings.setJavaScriptEnabled(false);
                    settings.setBlockNetworkLoads(true);
                    settings.setAllowContentAccess(false);
                    settings.setAllowFileAccess(false);
                    settings.setDomStorageEnabled(false);
                    view.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
                    view.setWebViewClient(new WebViewClient() {
                        @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest request) {
                            return !BLANK.equals(request.getUrl().toString());
                        }
                        @Override public void onPageFinished(WebView v, String url) {
                            if (v == view && timeout != null && BLANK.equals(url)) {
                                Log.i(TAG, "Blank document ready");
                                reply(sequence, true);
                            }
                        }
                        @Override public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail detail) {
                            if (v == view) {
                                remove();
                                if (timeout != null) reply(sequence, false);
                            }
                            return true;
                        }
                    });
                    resize(Math.max(1, width), Math.max(1, height));
                    timeout = () -> {
                        remove();
                        reply(sequence, false);
                    };
                    ui.postDelayed(timeout, 10000);
                    view.loadUrl(BLANK);
                    return;
                case "SIZE":
                    if (view == null || width < 1 || height < 1 || width > 8192 || height > 8192) break;
                    resize(width, height);
                    reply(sequence, true);
                    return;
                case "REMOVE":
                case "SHUTDOWN":
                    if ("SHUTDOWN".equals(verb)) initialized = false;
                    remove();
                    reply(sequence, true);
                    return;
            }
        } catch (RuntimeException | LinkageError error) {
            Log.w(TAG, "WebView command failed: " + error.getClass().getSimpleName());
            remove();
        }
        reply(sequence, false);
    }

    private void resize(int width, int height) {
        view.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY));
        view.layout(0, 0, width, height);
    }

    private void remove() {
        WebView previous = view;
        view = null;
        if (previous != null) previous.destroy();
    }

    void close() {
        if (closed) return;
        closed = true;
        ui.removeCallbacksAndMessages(null);
        thread.quit();
        remove();
    }
}
