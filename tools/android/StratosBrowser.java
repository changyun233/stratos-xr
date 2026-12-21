package com.winlator.cmod;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.SystemClock;
import android.util.Log;

import java.io.DataInputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;

// The Bionic winebrowser OPEN_URL protocol. Never enable the generic clipboard server
// for this shortcut, log launch URLs, or let Android dispatch to arbitrary packages.
final class StratosBrowser implements AutoCloseable {
    private static final String TAG = "StratosBrowser";
    private final Activity activity;
    private final ServerSocket listener;
    private long nextLaunch;

    private StratosBrowser(Activity activity) throws IOException {
        this.activity = activity;
        listener = new ServerSocket(20000, 2, InetAddress.getByAddress(new byte[]{127,0,0,1}));
    }

    static StratosBrowser start(Activity activity) {
        try {
            StratosBrowser bridge = new StratosBrowser(activity);
            Thread worker = new Thread(bridge::receive, "StratosBrowser");
            worker.setDaemon(true);
            worker.start();
            Log.i(TAG, "ready");
            return bridge;
        } catch (IOException | SecurityException unavailable) {
            Log.w(TAG, "unavailable");
            return null;
        }
    }

    private void receive() {
        while (!listener.isClosed()) {
            try (Socket client = listener.accept()) {
                client.setSoTimeout(1500);
                DataInputStream in = new DataInputStream(client.getInputStream());
                if (in.readInt() != 1) continue;
                int length = in.readInt();
                if (length < 1 || length > 16384) continue;
                byte[] data = new byte[length];
                in.readFully(data);
                int end = data[length - 1] == 0 ? length - 1 : length;
                String url = new String(data, 0, end, StandardCharsets.UTF_8);
                if ("https://stratos-browser-probe.invalid/".equals(url)) {
                    Log.i(TAG, "probe received");
                    continue;
                }
                if (!StratosLoginUri.allows(url)) {
                    Log.i(TAG, "ignored non-login URL");
                    continue;
                }
                activity.runOnUiThread(() -> open(url));
            } catch (IOException e) {
                if (!listener.isClosed()) Log.w(TAG, "incomplete request");
            }
        }
    }

    private void open(String url) {
        long now = SystemClock.elapsedRealtime();
        if (listener.isClosed() || !activity.hasWindowFocus() || activity.isFinishing() ||
                activity.isDestroyed() || now < nextLaunch) {
            Log.i(TAG, "inactive or duplicate");
            return;
        }
        nextLaunch = now + 3000;
        try {
            activity.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))
                    .addCategory(Intent.CATEGORY_BROWSABLE).setPackage("com.picoxr.browser"));
            Log.i(TAG, "opened");
        } catch (ActivityNotFoundException | SecurityException unavailable) {
            Log.w(TAG, "PICO browser unavailable");
        }
    }

    @Override public void close() {
        try { listener.close(); } catch (IOException ignored) {}
    }
}
