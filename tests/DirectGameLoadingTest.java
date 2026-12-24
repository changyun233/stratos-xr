package com.winlator.xr;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

public final class DirectGameLoadingTest {
    private static final class Timer implements DirectGameLoadingSession.Timer {
        Runnable task;
        long delay;

        @Override
        public void schedule(Runnable callback, long milliseconds) {
            task = callback;
            delay = milliseconds;
        }

        @Override
        public void cancel(Runnable callback) {
            require(task == callback);
            task = null;
        }
    }

    private static void require(boolean condition) {
        if (!condition) throw new AssertionError();
    }

    public static void main(String[] args) {
        List<String> reports = new ArrayList<>();
        Timer timer = new Timer();
        DirectGameLoadingSession session = new DirectGameLoadingSession(
            (loading, reason) -> reports.add(loading + ":" + reason), timer);
        session.stop("unused");
        require(reports.isEmpty());
        session.start();
        session.start();
        require(timer.delay == 30_000 && reports.equals(Arrays.asList("true:start")));
        timer.task.run();
        require(timer.task == null && reports.equals(Arrays.asList("true:start", "false:timeout")));
        session.start();
        session.stop("pause");
        session.stop("destroy");
        require(timer.task == null && reports.equals(
            Arrays.asList("true:start", "false:timeout", "true:start", "false:pause")));

        session.start();
        session.stop("request");
        require(timer.task == null && reports.subList(4, 6).equals(
            Arrays.asList("true:start", "false:request")));

        Timer failureTimer = new Timer();
        List<Boolean> calls = new ArrayList<>();
        DirectGameLoadingSession failure = new DirectGameLoadingSession((loading, reason) -> {
            calls.add(loading);
            if (loading || calls.size() == 2) throw new IllegalStateException(reason);
        }, failureTimer);
        try {
            failure.start();
            throw new AssertionError("expected reporter exception");
        } catch (IllegalStateException expected) {
            require(expected.getSuppressed().length == 1);
        }
        require(failureTimer.task != null);
        failureTimer.task.run();
        require(failureTimer.task == null && calls.equals(Arrays.asList(true, false, false)));
    }
}
