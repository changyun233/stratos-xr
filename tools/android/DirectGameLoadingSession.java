package com.winlator.xr;

/** One loading report with a bounded lifetime. Called on the activity thread. */
final class DirectGameLoadingSession {
    static final long TIMEOUT_MS = 30_000;
    private final Reporter reporter;
    private final Timer timer;
    private final Runnable timeout = () -> stop("timeout");
    private boolean active;

    interface Reporter {
        void report(boolean loading, String reason);
    }

    interface Timer {
        void schedule(Runnable task, long delay);
        void cancel(Runnable task);
    }

    DirectGameLoadingSession(Reporter reporter, Timer timer) {
        this.reporter = reporter;
        this.timer = timer;
    }

    void start() {
        if (active) return;
        active = true;
        try {
            timer.schedule(timeout, TIMEOUT_MS);
            reporter.report(true, "start");
        } catch (RuntimeException failure) {
            try {
                stop("start_error");
            } catch (RuntimeException resetFailure) {
                failure.addSuppressed(resetFailure);
            }
            throw failure;
        }
    }

    void stop(String reason) {
        if (!active) return;
        // If the report throws, keep the flag set so a lifecycle callback
        // or the pending timeout can retry the reset.
        reporter.report(false, reason);
        active = false;
        timer.cancel(timeout);
    }
}
