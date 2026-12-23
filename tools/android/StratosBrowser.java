package com.winlator.cmod;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.SystemClock;
import android.util.Log;

import java.io.BufferedReader;
import java.io.DataInputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.EnumSet;
import java.util.Locale;

// The Bionic winebrowser OPEN_URL protocol plus a localhost loopback OAuth redirect
// capture channel for CEF-free Xbox Live sign-in. Never enable the generic clipboard
// server, log launch/callback URLs or tokens, or dispatch to arbitrary packages.
final class StratosBrowser implements AutoCloseable {
    private static final String TAG = "StratosBrowser";
    private static final int MAX_URL_BYTES = 16384;
    private final Activity activity;
    private final ServerSocket listener;
    private final ServerSocket callbackListener;
    private final File callbackFile;
    private long nextLaunch;

    private StratosBrowser(Activity activity, File callbackFile) throws IOException {
        this.activity = activity;
        this.callbackFile = callbackFile;
        InetAddress loopback = InetAddress.getByAddress(new byte[]{127, 0, 0, 1});
        this.listener = new ServerSocket(20000, 2, loopback);
        ServerSocket cb = null;
        if (callbackFile != null) {
            cb = new ServerSocket(0, 4, loopback);
        }
        this.callbackListener = cb;
    }

    static StratosBrowser start(Activity activity) {
        return start(activity, null);
    }

    static StratosBrowser start(Activity activity, File callbackFile) {
        try {
            StratosBrowser bridge = new StratosBrowser(activity, callbackFile);
            Thread worker = new Thread(bridge::receive, "StratosBrowser");
            worker.setDaemon(true);
            worker.start();
            if (bridge.callbackListener != null) {
                Thread cbWorker = new Thread(bridge::receiveCallback, "StratosOAuthCallback");
                cbWorker.setDaemon(true);
                cbWorker.start();
                Log.i(TAG, "callback-ready");
            }
            Log.i(TAG, "ready");
            return bridge;
        } catch (IOException | SecurityException unavailable) {
            Log.w(TAG, "unavailable");
            return null;
        }
    }

    int getCallbackPort() {
        return callbackListener != null ? callbackListener.getLocalPort() : -1;
    }

    private void receive() {
        while (!listener.isClosed()) {
            try (Socket client = listener.accept()) {
                client.setSoTimeout(1500);
                DataInputStream in = new DataInputStream(client.getInputStream());
                if (in.readInt() != 1) continue;
                int length = in.readInt();
                if (length < 1 || length > MAX_URL_BYTES) continue;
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

    private void receiveCallback() {
        int port = callbackListener.getLocalPort();
        while (!callbackListener.isClosed()) {
            try (Socket client = callbackListener.accept()) {
                client.setSoTimeout(2000);
                BufferedReader reader = new BufferedReader(
                        new InputStreamReader(client.getInputStream(), StandardCharsets.US_ASCII));
                String requestLine = reader.readLine();
                if (requestLine == null || requestLine.length() > MAX_URL_BYTES + 32) {
                    sendHttp(client.getOutputStream(), "400 Bad Request", "Invalid request");
                    continue;
                }
                String[] parts = requestLine.split(" ");
                if (parts.length < 2 || !"GET".equals(parts[0]) || !parts[1].startsWith("/")) {
                    sendHttp(client.getOutputStream(), "400 Bad Request", "Unsupported request");
                    continue;
                }
                String hostHeader = null;
                String line;
                int headers = 0;
                while ((line = reader.readLine()) != null && !line.isEmpty() && headers++ < 64) {
                    int colon = line.indexOf(':');
                    if (colon > 0 && "host".equals(line.substring(0, colon).trim().toLowerCase(Locale.ROOT))) {
                        hostHeader = line.substring(colon + 1).trim();
                    }
                }
                String expected1 = "127.0.0.1:" + port;
                String expected2 = "localhost:" + port;
                if (hostHeader == null ||
                        (!expected1.equalsIgnoreCase(hostHeader) && !expected2.equalsIgnoreCase(hostHeader))) {
                    sendHttp(client.getOutputStream(), "403 Forbidden", "Invalid host");
                    continue;
                }
                String fullUri = "http://" + expected1 + parts[1];
                if (!StratosLoginUri.allowsCallback(fullUri)) {
                    sendHttp(client.getOutputStream(), "404 Not Found", "Ignored callback");
                    Log.i(TAG, "ignored callback");
                    continue;
                }
                writeCallbackAtomic(fullUri.getBytes(StandardCharsets.UTF_8));
                sendHttp(client.getOutputStream(), "200 OK",
                        "Sign-in received. You may return to StratosXR.");
                Log.i(TAG, "callback-captured");
            } catch (IOException e) {
                if (!callbackListener.isClosed()) Log.w(TAG, "callback-error");
            }
        }
    }

    private void writeCallbackAtomic(byte[] payload) throws IOException {
        File parent = callbackFile.getParentFile();
        if (parent != null && !parent.exists() && !parent.mkdirs()) {
            throw new IOException();
        }
        File tmp = new File(parent, callbackFile.getName() + ".tmp");
        tmp.delete();
        try (OutputStream out = java.nio.channels.Channels.newOutputStream(
                Files.newByteChannel(tmp.toPath(),
                        EnumSet.of(StandardOpenOption.WRITE, StandardOpenOption.CREATE_NEW),
                        PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------"))))) {
            out.write(payload);
        } catch (IOException e) {
            tmp.delete();
            throw e;
        }
        Files.move(tmp.toPath(), callbackFile.toPath(),
                StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
    }

    private static void sendHttp(OutputStream out, String status, String message) throws IOException {
        byte[] body = ("<!doctype html><html><body><p>" + message + "</p></body></html>")
                .getBytes(StandardCharsets.UTF_8);
        String header = "HTTP/1.1 " + status + "\r\n"
                + "Content-Type: text/html; charset=utf-8\r\n"
                + "Content-Length: " + body.length + "\r\n"
                + "Connection: close\r\n\r\n";
        out.write(header.getBytes(StandardCharsets.US_ASCII));
        out.write(body);
        out.flush();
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
        if (callbackListener != null) {
            try { callbackListener.close(); } catch (IOException ignored) {}
        }
    }
}
