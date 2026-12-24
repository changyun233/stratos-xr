package com.winlator.cmod;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.Gravity;
import android.view.WindowManager;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import com.google.zxing.BarcodeFormat;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.qrcode.QRCodeWriter;
import com.winlator.xr.runtime.Pico;
import in.dragonbra.javasteam.enums.EOSType;
import in.dragonbra.javasteam.networking.steam3.ProtocolTypes;
import in.dragonbra.javasteam.steam.discovery.ServerRecord;
import in.dragonbra.javasteam.steam.authentication.AuthPollResult;
import in.dragonbra.javasteam.steam.authentication.AuthSessionDetails;
import in.dragonbra.javasteam.steam.authentication.QrAuthSession;
import in.dragonbra.javasteam.steam.steamclient.SteamClient;
import in.dragonbra.javasteam.steam.steamclient.callbacks.ConnectedCallback;
import in.dragonbra.javasteam.steam.steamclient.callbacks.DisconnectedCallback;
import in.dragonbra.javasteam.steam.steamclient.configuration.SteamConfiguration;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONArray;
import org.json.JSONObject;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.Arrays;
import java.util.EnumSet;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** One Steam Guard sign-in for the prepared MSFS shortcut. No host account import. */
public final class StratosSteamActivity extends Activity {
    private static final int APP_ID = 2537590;
    private StratosSessionStore sessions;
    private String action;
    private final Handler main = new Handler(Looper.getMainLooper());
    private ImageView image;
    private TextView status;
    private File qr, transfer, xboxTransfer, shortcut;
    private int container;
    private Thread worker;
    private volatile boolean cancelled;
    private boolean launched;
    private boolean xboxResumed;
    private boolean immersive;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER);
        layout.setBackgroundColor(Color.rgb(16, 26, 38));
        status = new TextView(this);
        status.setGravity(Gravity.CENTER);
        status.setTextColor(Color.WHITE);
        status.setTextSize(18);
        status.setPadding(20, 20, 20, 20);
        image = new ImageView(this);
        layout.addView(status);
        layout.addView(image, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(layout);
        container = getIntent().getIntExtra("container_id", -1);
        File drive = new File(getFilesDir(), "imagefs/home/xuser-" + container + "/.wine/drive_c");
        shortcut = new File(drive, "users/xuser/Desktop/StratosSteam.desktop");
        transfer = new File(drive, "stratos-xr/steam-session.bin");
        xboxTransfer = new File(drive, "stratos-xr/xbox-session.bin");
        qr = new File(getCacheDir(), "stratos-qr.png");
        // Only the app-private launch request can authorize a saved session.
        File request = new File(getFilesDir(), "stratos-request-" + container);
        long age = System.currentTimeMillis() - request.lastModified();
        try {
            if (container < 1 || !request.isFile() || age < 0 || age >= 30000 ||
                    request.length() > 16) throw new IOException();
            String value = new String(Files.readAllBytes(request.toPath()), StandardCharsets.US_ASCII).trim();
            if (!request.delete() || !("resume".equals(value) || "fresh".equals(value) ||
                    "forget".equals(value))) throw new IOException();
            action = value;
        } catch (IOException denied) {
            finish();
            return;
        }
        sessions = new StratosSessionStore(this, container);
        qr.delete();
        transfer.delete();
        xboxTransfer.delete();
        if (!"forget".equals(action) && (!shortcut.isFile() ||
                !new File(drive, "stratos-xr/dockhost.exe").isFile())) {
            show("setup", "Steam launch profile missing.");
            return;
        }
        if (!"forget".equals(action)) {
            try {
                immersive = Files.readAllLines(shortcut.toPath()).contains("stratosWindow=0");
            } catch (IOException unavailable) {
                show("setup", "Steam launch profile unreadable.");
                return;
            }
        }
        worker = new Thread(this::authenticate, "StratosSteam");
        worker.start();
    }

    private void show(String stage, String text) {
        // Only fixed status labels are logged. Never log auth responses or exceptions.
        android.util.Log.i("StratosSteam", stage);
        main.post(() -> {
            if (cancelled) return;
            status.setText(text);
            if (!"qr".equals(stage)) {
                qr.delete();
                image.setImageDrawable(null);
            }
        });
    }

    private <T> T await(SteamClient client, Class<T> type) throws Exception {
        long end = SystemClock.elapsedRealtime() + 30000;
        while (!cancelled && SystemClock.elapsedRealtime() < end) {
            Object event = client.waitForCallback(500);
            if (type.isInstance(event)) return type.cast(event);
            if (event instanceof DisconnectedCallback) throw new IOException();
        }
        throw new TimeoutException();
    }

    private SteamClient connect() throws Exception {
        // The bundled JavaSteam transport is TCP-only. Get the TCP list
        // directly instead of selecting a WebSocket CM from the mixed list.
        HttpsURLConnection directory = (HttpsURLConnection) new URL(
                "https://api.steampowered.com/ISteamDirectory/GetCMList/v1/?cellid=0").openConnection();
        directory.setConnectTimeout(10000);
        directory.setReadTimeout(10000);
        directory.setInstanceFollowRedirects(false);
        JSONArray servers;
        try (InputStream input = directory.getInputStream();
             java.util.Scanner scanner = new java.util.Scanner(input, "UTF-8")) {
            servers = new JSONObject(scanner.useDelimiter("\\A").next())
                    .getJSONObject("response").getJSONArray("serverlist");
        } finally {
            directory.disconnect();
        }
        SteamConfiguration config = SteamConfiguration.create(b -> {
            b.withProtocolTypes(EnumSet.of(ProtocolTypes.TCP));
            b.withDirectoryFetch(false);
            b.withConnectionTimeout(10000L);
        });
        for (int i = 0; i < Math.min(4, servers.length()) && !cancelled; ++i) {
            ServerRecord server = ServerRecord.tryCreateSocketServer(servers.getString(i));
            if (server == null) continue;
            SteamClient client = new SteamClient(config);
            try {
                client.connect(server);
                await(client, ConnectedCallback.class);
                return client;
            } catch (IOException | TimeoutException e) {
                client.disconnect();
                android.util.Log.i("StratosSteam", "retry-connect");
            }
        }
        throw new IOException();
    }

    private void authenticate() {
        SteamClient client = null;
        String stage = "connect";
        try {
            stage = "session";
            if ("forget".equals(action)) {
                sessions.forget();
                sessions.clearXboxGrant();
                show("forgotten", "Saved Steam sign-in cleared on this headset.");
                main.postDelayed(this::finish, 1200);
                return;
            }
            if ("resume".equals(action)) {
                byte[] grant = null;
                try {
                    grant = sessions.load();
                } catch (Exception unavailable) {
                    android.util.Log.i("StratosSteam", "session-unavailable");
                }
                if (grant != null) {
                    try {
                        if (cancelled) return;
                        stage = "handoff";
                        writeOnce(transfer, grant);
                        resumeXboxGrant();
                        android.util.Log.i("StratosSteam", "session-resumed");
                        main.post(this::launch);
                        return;
                    } finally {
                        Arrays.fill(grant, (byte) 0);
                    }
                }
            }
            stage = "connect";
            show(stage, "StratosXR  ·  Connecting to Steam…");
            client = connect();
            stage = "challenge";
            show(stage, "Requesting Steam Guard sign-in…");
            AuthSessionDetails request = new AuthSessionDetails();
            request.clientOSType = EOSType.AndroidUnknown;
            request.deviceFriendlyName = "StratosXR PICO Space Pro";
            request.persistentSession = true;
            QrAuthSession session = client.getAuthentication().beginAuthSessionViaQR(request)
                    .get(30, TimeUnit.SECONDS);
            stage = "approval";
            var pending = session.pollingWaitForResult();
            String previous = "";
            long deadline = SystemClock.elapsedRealtime() + 180000;
            while (!cancelled && !pending.isDone() && SystemClock.elapsedRealtime() < deadline) {
                String url = session.getChallengeUrl();
                if (url != null && !url.equals(previous)) {
                    displayQr(url);
                    previous = url;
                }
                Thread.sleep(500);
            }
            if (cancelled) return;
            AuthPollResult result = pending.get(1, TimeUnit.SECONDS);
            stage = "account";
            show(stage, "Confirming Steam sign-in…");
            // The subject identifies which account the Windows client should
            // log on. Only Valve's client may authenticate and check ownership.
            String[] fields = result.getRefreshToken().split("\\.", -1);
            if (fields.length != 3) throw new IOException();
            byte[] payload = android.util.Base64.decode(fields[1], android.util.Base64.URL_SAFE);
            long id, expiry;
            try {
                JSONObject claims = new JSONObject(new String(payload, StandardCharsets.UTF_8));
                id = Long.parseLong(claims.getString("sub"));
                expiry = claims.optLong("exp", 0);
            } finally {
                Arrays.fill(payload, (byte) 0);
            }
            client.disconnect();
            client = null;
            stage = "handoff";
            if (cancelled) return;
            handoff(id, result, expiry);
            main.post(this::launch);
        } catch (Exception e) {
            if (!cancelled) show("failed-" + stage + "-" + e.getClass().getSimpleName(),
                    "Steam sign-in stopped (" + stage + "). Please retry from StratosXR.");
        } finally {
            if (client != null) client.disconnect();
        }
    }

    private void displayQr(String url) throws Exception {
        BitMatrix matrix = new QRCodeWriter().encode(url, BarcodeFormat.QR_CODE, 420, 420);
        Bitmap bitmap = Bitmap.createBitmap(420, 420, Bitmap.Config.RGB_565);
        for (int y = 0; y < 420; y++)
            for (int x = 0; x < 420; x++)
                bitmap.setPixel(x, y, matrix.get(x, y) ? Color.BLACK : Color.WHITE);
        if (cancelled) return;
        // An optional local viewer mirrors only this challenge over authorized ADB.
        File tmp = File.createTempFile("qr-", ".png", getCacheDir());
        try {
            try (FileOutputStream out = new FileOutputStream(tmp)) {
                if (!bitmap.compress(Bitmap.CompressFormat.PNG, 100, out)) throw new IOException();
            }
            Files.move(tmp.toPath(), qr.toPath(), StandardCopyOption.ATOMIC_MOVE);
        } finally {
            tmp.delete();
        }
        if (cancelled) { qr.delete(); return; }
        show("qr", "Steam Guard  ·  Scan to launch Microsoft Flight Simulator 2024 on PICO"
                + "\nRemember this Steam sign-in on this headset");
        main.post(() -> { if (!cancelled) image.setImageBitmap(bitmap); });
    }

    private void handoff(long id, AuthPollResult result, long expiry) throws Exception {
        byte[] account = result.getAccountName().getBytes(StandardCharsets.UTF_8);
        byte[] token = result.getRefreshToken().getBytes(StandardCharsets.UTF_8);
        byte[] data = new byte[24 + account.length + token.length];
        try {
            if (account.length < 1 || account.length > 64 || token.length < 1 || token.length > 8192)
                throw new IOException();
            // Madeira Dock MDOCK001, consumed by Valve's client in the same app sandbox.
            ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
                    .put("MDOCK001".getBytes(StandardCharsets.US_ASCII)).putLong(id).putInt(APP_ID)
                    .putShort((short) account.length).putShort((short) token.length).put(account).put(token);
            writeOnce(transfer, data);
            resumeXboxGrant();
            if (!cancelled) {
                try {
                    sessions.save(data, expiry);
                    android.util.Log.i("StratosSteam", "session-saved");
                } catch (Exception unavailable) {
                    // Never fall back to storing a persistent plaintext grant.
                    android.util.Log.i("StratosSteam", "session-not-saved");
                }
            }
        } finally {
            Arrays.fill(account, (byte) 0);
            Arrays.fill(token, (byte) 0);
            Arrays.fill(data, (byte) 0);
        }
    }

    private void resumeXboxGrant() {
        byte[] xbox = null;
        try {
            xbox = sessions.loadXboxGrant();
            if (xbox != null && !cancelled) {
                writeOnce(xboxTransfer, xbox);
                xboxResumed = true;
                android.util.Log.i("StratosSteam", "xbox-session-resumed");
            }
        } catch (Exception unavailable) {
            android.util.Log.i("StratosSteam", "xbox-session-unavailable");
        } finally {
            if (xbox != null) Arrays.fill(xbox, (byte) 0);
        }
    }

    private void writeOnce(File target, byte[] data) throws IOException {
        try (java.io.OutputStream out = java.nio.channels.Channels.newOutputStream(
                Files.newByteChannel(target.toPath(), EnumSet.of(java.nio.file.StandardOpenOption.WRITE,
                        java.nio.file.StandardOpenOption.CREATE_NEW),
                        java.nio.file.attribute.PosixFilePermissions.asFileAttribute(
                                java.nio.file.attribute.PosixFilePermissions.fromString("rw-------"))))) {
            out.write(data);
        } catch (IOException e) {
            target.delete();
            throw e;
        }
    }

    private void launch() {
        if (cancelled) { transfer.delete(); xboxTransfer.delete(); return; }
        show("launch", "Steam  \u00b7  Starting Microsoft Flight Simulator 2024\u2026");
        main.postDelayed(transfer::delete, 60000);
        main.postDelayed(xboxTransfer::delete, 60000);
        Intent intent = new Intent(this, immersive ? Pico.class : XServerDisplayActivity.class)
                .putExtra("container_id", container)
                .putExtra("shortcut_path", shortcut.getAbsolutePath())
                .putExtra("shortcut_name", "StratosSteam");
        if (xboxResumed) intent.putExtra("stratosXboxResume", true);
        startActivity(intent);
        launched = true;
        finish();
    }

    @Override protected void onDestroy() {
        cancelled = true;
        if (worker != null) worker.interrupt();
        if (action != null && qr != null) qr.delete();
        if (action != null && transfer != null && !launched) transfer.delete();
        if (action != null && xboxTransfer != null && !launched) xboxTransfer.delete();
        super.onDestroy();
    }
}
