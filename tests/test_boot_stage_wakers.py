import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.boot_stage_wakers import WAKER_SQL, role_query, summarize


class WakeAssociationTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("trace_start", 0, lambda: 0)
        self.db.create_function("trace_end", 0, lambda: 100)
        self.db.executescript("""
            CREATE TABLE process(upid INTEGER, pid INTEGER, name TEXT);
            CREATE TABLE thread(utid INTEGER, upid INTEGER, tid INTEGER, name TEXT);
            CREATE TABLE thread_state(
                id INTEGER, utid INTEGER, ts INTEGER, dur INTEGER, state TEXT, ucpu INTEGER,
                waker_utid INTEGER, waker_id INTEGER, irq_context INTEGER
            );
            CREATE TABLE sched(utid INTEGER, ts INTEGER, dur INTEGER, ucpu INTEGER);
            CREATE TABLE ftrace_event(
                ts INTEGER, name TEXT, arg_set_id INTEGER, common_flags INTEGER, utid INTEGER
            );
            CREATE TABLE args(arg_set_id INTEGER, key TEXT, int_value INTEGER);
            INSERT INTO process VALUES (1, 10, NULL);
            INSERT INTO thread VALUES (1, 1, 10, 'private process'), (2, 1, 11, 'ACE: WorkerThr1');
            INSERT INTO thread_state VALUES
                (1, 1, 1, 9, 'Running', 0, NULL, NULL, NULL),
                (2, 1, 10, 20, 'S', NULL, NULL, NULL, NULL),
                (3, 1, 30, 5, 'R', NULL, 2, 10, 0),
                (4, 1, 35, 6, 'Running', 0, NULL, NULL, NULL),
                (5, 1, 41, 3, 'R+', NULL, NULL, NULL, NULL),
                (6, 1, 44, 6, 'Running', 0, NULL, NULL, NULL),
                (10, 2, 11, 30, 'Running', 1, NULL, NULL, NULL);
            INSERT INTO sched VALUES (1, 35, 6, 0);
            INSERT INTO ftrace_event VALUES (30, 'sched_waking', 1, 1, 2);
            INSERT INTO args VALUES (1, 'pid', 10);
        """)

    def report(self, sql=WAKER_SQL):
        rows = self.db.execute(sql.replace("__PID__", "10")).fetchall()
        return summarize([("vfs4", "window.pftrace", rows)])["vfs4"]

    def association(self):
        wake, = self.report()["wake_associations"]
        return wake

    def test_joins_waker_and_separates_sleep_and_ready(self):
        report = self.report()
        self.assertEqual(report["state_ns"]["R+"], 3)
        self.assertEqual(report["ready_predecessor_ns"], {"R": {"S": 5}, "R+": {"Running": 3}})
        self.assertEqual(report["wake_associations"], [{
            "closure": "closed", "role": "worker", "events": 1, "sleep_ns": 20, "wake_ready_ns": 5,
        }])

    def test_interrupt_is_never_assigned_to_running_worker(self):
        self.db.execute("UPDATE thread_state SET irq_context=1 WHERE id=3")
        for flags, expected in ((9, "hardirq"), (17, "softirq"), (25, "hardirq"),
                                (None, "interrupt_context_unknown")):
            with self.subTest(flags=flags):
                self.db.execute("UPDATE ftrace_event SET common_flags=?", (flags,))
                self.assertEqual(self.association()["role"], expected)

    def test_missing_or_conflicting_raw_event_is_unknown(self):
        self.db.execute("UPDATE ftrace_event SET utid=8")
        self.assertEqual(self.association()["role"], "unknown_waker")
        self.db.execute("UPDATE ftrace_event SET ts=31")
        self.assertEqual(self.association()["role"], "unknown_wake_context")

    def test_rejects_waker_state_that_ended_at_wake(self):
        self.db.execute("UPDATE thread_state SET dur=19 WHERE id=10")
        self.assertEqual(self.association()["role"], "unknown_waker")

    def test_missing_runnable_edge_does_not_create_attribution(self):
        self.db.execute("DELETE FROM thread_state WHERE id=3")
        self.db.execute("UPDATE thread_state SET ts=30 WHERE id=4")
        wake = self.association()
        self.assertEqual(wake["closure"], "direct_running")
        self.assertEqual(wake["wake_ready_ns"], 0)

    def test_gap_and_sched_mismatch_are_separate(self):
        self.db.execute("UPDATE sched SET dur=4")
        self.assertEqual(self.association()["closure"], "unmatched_sched")
        self.db.execute("UPDATE thread_state SET ts=36 WHERE id=4")
        self.assertEqual(self.association()["closure"], "state_gap")

    def test_excludes_left_and_right_open_episodes(self):
        self.db.execute("UPDATE thread_state SET dur=-1 WHERE id=4")
        self.assertEqual(self.association()["closure"], "window_boundary")
        self.db.execute("DELETE FROM thread_state WHERE id=1")
        self.db.execute("UPDATE thread_state SET dur=6 WHERE id=4")
        self.assertEqual(self.association()["closure"], "window_boundary")

    def test_open_sleep_has_count_without_inferred_duration(self):
        self.db.execute("UPDATE thread_state SET dur=-1 WHERE id=2")
        wake = self.association()
        self.assertEqual(wake["closure"], "window_boundary")
        self.assertEqual(wake["sleep_ns"], 0)

    def test_attributes_only_selected_workers_clipped_states(self):
        self.db.executescript("""
            UPDATE thread_state SET ts=21 WHERE id=10;
            INSERT INTO thread_state VALUES
                (11, 2, 7, 7, 'R+', NULL, NULL, NULL, NULL),
                (12, 2, 14, 5, 'S', NULL, NULL, NULL, NULL),
                (13, 2, 19, 2, 'D', NULL, NULL, NULL, NULL),
                (14, 3, 10, 20, 'Running', 2, NULL, NULL, NULL);
        """)
        report = self.report()
        expected = {"running": 9, "runnable": 4, "sleeping": 5, "other": 2}
        self.assertEqual(report["worker_overlap_ns"], expected)
        self.assertEqual(report["worker_overlap_by_window_ns"]["window.pftrace"], expected)
        self.assertEqual(sum(expected.values()), self.association()["sleep_ns"])

    def test_gap_and_conflicting_worker_states_count_once_as_unknown(self):
        self.db.execute(
            "INSERT INTO thread_state VALUES (11, 2, 12, 4, 'R', NULL, NULL, NULL, NULL)"
        )
        self.assertEqual(self.report()["worker_overlap_ns"], {"running": 15, "unknown": 5})

    def test_non_worker_wakes_have_no_worker_overlap(self):
        self.db.execute("UPDATE thread_state SET irq_context=1 WHERE id=3")
        self.db.execute("UPDATE ftrace_event SET common_flags=9")
        self.assertEqual(self.report()["worker_overlap_ns"], {})

    def test_ready_time_remains_unattributed_when_predecessor_has_a_gap(self):
        self.db.execute("UPDATE thread_state SET dur=19 WHERE id=2")
        self.assertEqual(self.report()["ready_predecessor_ns"]["R"], {"unknown": 5})

    def test_old_cpu_occupancy_and_migration_are_reported_per_ready_state(self):
        self.db.executescript("""
            INSERT INTO thread VALUES (3, 1, 12, 'game other'), (4, 2, 18, 'wineserver'),
                (5, 3, 19, 'outside game'), (0, NULL, 0, 'idle');
            INSERT INTO thread_state VALUES
                (7, 1, 50, 4, 'R', NULL, NULL, NULL, NULL),
                (8, 1, 54, 6, 'Running', 2, NULL, NULL, NULL);
            INSERT INTO sched VALUES (2, 41, 2, 0), (5, 43, 1, 2), (1, 44, 6, 0),
                (4, 50, 1, 0), (5, 51, 1, 0), (3, 52, 1, 0), (0, 53, 1, 0), (1, 54, 6, 2);
        """)
        report = self.report()
        self.assertEqual(report["old_cpu_occupancy_ns"], {
            "R": {"wineserver": 1, "external_thread": 1, "game_other": 1, "idle": 1},
            "R+": {"worker": 2, "unknown": 1},
        })
        self.assertEqual(report["resume_cpu_ns"], {"R": {"migrated": 4}, "R+": {"same_cpu": 3}})

    def test_old_cpu_conflicting_slices_count_once_as_unknown(self):
        self.db.execute("INSERT INTO thread VALUES (3, 1, 12, 'game other')")
        self.db.execute("INSERT INTO sched VALUES (2, 41, 2, 0), (3, 42, 2, 0)")
        report = self.report()
        self.assertEqual(report["old_cpu_occupancy_ns"], {"R+": {"worker": 1, "game_other": 1, "unknown": 1}})
        self.assertEqual(report["resume_cpu_ns"], {"R+": {"unknown": 3}})

    def test_old_cpu_without_verified_prior_run_is_unknown(self):
        self.db.execute("DELETE FROM sched")
        self.db.execute("INSERT INTO sched VALUES (2, 41, 3, 0), (1, 44, 6, 0)")
        report = self.report()
        self.assertEqual(report["old_cpu_occupancy_ns"], {"R+": {"unknown": 3}})
        self.assertEqual(report["resume_cpu_ns"], {"R+": {"unknown": 3}})

    def test_old_cpu_slice_crossing_tile_is_not_counted_twice(self):
        self.db.create_function("trace_end", 0, lambda: 1000000000)
        self.db.executescript("""
            INSERT INTO sched VALUES (2, 41, 3, 0), (1, 44, 6, 0);
            UPDATE thread_state SET ts=ts*6000000,dur=dur*6000000;
            UPDATE sched SET ts=ts*6000000,dur=dur*6000000;
            UPDATE ftrace_event SET ts=ts*6000000;
        """)
        report = self.report()
        self.assertEqual(report["old_cpu_occupancy_ns"], {"R+": {"worker": 18000000}})
        self.assertEqual(report["resume_cpu_ns"], {"R+": {"same_cpu": 18000000}})

    def test_external_occupancy_uses_a_strict_public_process_allowlist(self):
        self.db.executescript("""
            INSERT INTO process VALUES (2, 20, NULL);
            INSERT INTO thread VALUES (3, 2, 20, 'private name'), (4, 2, 21, 'surfaceflinger');
            INSERT INTO sched VALUES (4, 41, 3, 0), (1, 44, 6, 0);
        """)
        for process_name, expected in (
            ("com.picoxr.systemui", "external_pico_system"),
            ("com.winlator.cmod:vr_process", "external_winlator_host"),
            ("winedevice.exe", "external_wine_other"),
            ("surfaceflinger", "external_media_compositor"),
            ("system_server", "external_other_known"),
            ("com.picoxr.systemui.unlisted", "external_unknown"),
            (None, "external_unknown"),
        ):
            with self.subTest(process_name=process_name):
                self.db.execute("UPDATE process SET name=? WHERE upid=2", (process_name,))
                report = self.report()
                self.assertEqual(report["old_cpu_occupancy_ns"], {"R+": {"external_thread": 3}})
                self.assertEqual(report["external_occupancy_ns"], {"R+": {expected: 3}})
                self.assertNotIn("private name", str(report))

    def test_external_occupancy_requires_a_unique_leader_for_name_fallback(self):
        self.db.executescript("""
            INSERT INTO process VALUES (2, 20, NULL);
            INSERT INTO thread VALUES (3, 2, 20, 'surfaceflinger'), (4, 2, 21, 'another worker');
            INSERT INTO sched VALUES (4, 41, 3, 0), (1, 44, 6, 0);
        """)
        self.assertEqual(self.report()["external_occupancy_ns"], {"R+": {"external_media_compositor": 3}})
        self.db.execute("INSERT INTO thread VALUES (5, 2, 20, 'surfaceflinger')")
        self.assertEqual(self.report()["external_occupancy_ns"], {"R+": {"external_unknown": 3}})

    def test_opt_in_accepts_only_same_trace_verified_processes(self):
        self.db.executescript("""
            INSERT INTO process VALUES (2, 20, NULL);
            INSERT INTO thread VALUES (3, 2, 20, 'surfaceflinger');
            INSERT INTO sched VALUES (3, 41, 3, 0), (1, 44, 6, 0);
        """)
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "sample.pftrace"
            trace.write_bytes(b"sample")
            data = {
                "version": 1, "trace_sha256": hashlib.sha256(b"sample").hexdigest(),
                "roles": [{"pid": 20, "role": "external_pico_system"}],
            }
            meta = {"pid": 10, "public_component_roles": data}
            sql = role_query(trace, meta)
            self.assertEqual(self.report(sql)["external_occupancy_ns"], {"R+": {"external_pico_system": 3}})
            self.db.execute("INSERT INTO process VALUES (3, 20, NULL)")
            self.assertEqual(self.report(sql)["external_occupancy_ns"], {"R+": {"external_unknown": 3}})
            self.db.execute("DELETE FROM process WHERE upid=3")
            trace.write_bytes(b"swapped")
            self.assertEqual(self.report(role_query(trace, meta))["external_occupancy_ns"],
                             {"R+": {"external_unknown": 3}})
            self.assertEqual(self.report(role_query(trace, {"pid": 10}))["external_occupancy_ns"],
                             {"R+": {"external_media_compositor": 3}})

    def test_invalid_opt_in_metadata_never_reverts_to_legacy_name_matching(self):
        self.db.executescript("""
            INSERT INTO process VALUES (2, 20, 'surfaceflinger');
            INSERT INTO thread VALUES (3, 2, 20, 'surfaceflinger');
            INSERT INTO sched VALUES (3, 41, 3, 0), (1, 44, 6, 0);
        """)
        for roles in ([], [{"pid": 20, "role": "unlisted"}],
                      [{"pid": 20, "role": "external_media_compositor"}] * 2,
                      [{"pid": 10, "role": "external_media_compositor"}]):
            data = {"version": 1, "roles": roles}
            sql = role_query(Path("unused"), {"pid": 10, "public_component_roles": data})
            self.assertEqual(self.report(sql)["external_occupancy_ns"], {"R+": {"external_unknown": 3}})


if __name__ == "__main__":
    unittest.main()
