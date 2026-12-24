package com.winlator.xr;

import android.app.GameManager;
import android.app.GameState;
import android.content.Context;
import android.os.Build;
import android.os.FileObserver;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import java.io.File;

/** Opt-in experiment for the Direct XR Activity in the isolated test build. */
final class DirectGameLoading {
    private static final String TAG = "StratosGameLoading";
    private static final String REQUEST = ".stratos-direct-game-loading-once";
    private static final String STOP = ".stratos-direct-game-loading-stop";
    private static final long REQUEST_MAX_AGE_MS = 120_000;
    private final Handler main = new Handler(Looper.getMainLooper());
    private DirectGameLoadingSession session;
    private FileObserver observer;

    @SuppressWarnings("deprecation") // File-based constructor requires API 29.
    void onResume(Context context) {
        File home = new File(context.getFilesDir(), "imagefs/home/xuser-4");
        if (!home.isDirectory()) return;
        if (observer != null) observer.stopWatching();
        observer = new FileObserver(home.getPath(), FileObserver.CLOSE_WRITE | FileObserver.MOVED_TO) {
            @Override
            public void onEvent(int event, String path) {
                if (REQUEST.equals(path) || STOP.equals(path)) {
                    main.post(() -> {
                        if (observer == this) consume(context, new File(home, path));
                    });
                }
            }
        };
        observer.startWatching();
        consume(context, new File(home, STOP));
        consume(context, new File(home, REQUEST));
    }

    void onLeave(String reason) {
        if (observer != null) {
            observer.stopWatching();
            observer = null;
        }
        stop(reason);
    }

    private void consume(Context context, File marker) {
        // Delete is a single-use claim, including when the API is unavailable.
        if (!marker.isFile()) return;
        long age = System.currentTimeMillis() - marker.lastModified();
        if (!marker.delete()) return;
        if (age < 0 || age > REQUEST_MAX_AGE_MS) {
            Log.i(TAG, "expired loading request");
            return;
        }
        if (STOP.equals(marker.getName())) {
            stop("request");
            return;
        }
        if (session != null) {
            stop("restart");
            if (session != null) return;
        }

        if (Build.VERSION.SDK_INT < 33) {
            Log.i(TAG, "unsupported sdk=" + Build.VERSION.SDK_INT);
            return;
        }
        try {
            session = Api33.create(context);
            session.start();
        } catch (RuntimeException error) {
            Log.w(TAG, "loading start failed", error);
        }
    }

    void stop(String reason) {
        if (session == null) return;
        try {
            session.stop(reason);
            session = null;
        } catch (RuntimeException error) {
            Log.w(TAG, "loading reset failed reason=" + reason, error);
        }
    }

    // Keep API-33 types out of the class loaded on older devices.
    private static final class Api33 {
        static DirectGameLoadingSession create(Context context) {
            GameManager manager = context.getSystemService(GameManager.class);
            if (manager == null) throw new IllegalStateException("GameManager unavailable");
            Handler handler = new Handler(Looper.getMainLooper());
            return new DirectGameLoadingSession((loading, reason) -> {
                manager.setGameState(new GameState(loading, GameState.MODE_UNKNOWN));
                Log.i(TAG, "reported loading=" + loading + " reason=" + reason);
            }, new DirectGameLoadingSession.Timer() {
                @Override
                public void schedule(Runnable task, long delay) {
                    if (!handler.postDelayed(() -> {
                        try {
                            task.run();
                        } catch (RuntimeException error) {
                            Log.w(TAG, "loading timeout reset failed", error);
                        }
                    }, delay)) {
                        throw new IllegalStateException("Game loading timer unavailable");
                    }
                }

                @Override
                public void cancel(Runnable task) {
                    handler.removeCallbacksAndMessages(null);
                }
            });
        }
    }
}
