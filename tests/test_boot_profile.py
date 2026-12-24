import json
import sqlite3
import unittest

from scripts import boot_profile as profile


S = profile.S
ORIGIN = 41000 * S
RECORD = {
    "schema_version": 1, "platform": "pico", "clock": "CLOCK_BOOTTIME", "pid": 42,
    "start_ticks": 4100000, "build_id": "12345", "cache_state": "warm",
    "process_created": {"earliest_ns": ORIGIN, "latest_ns": ORIGIN + 9_999_999},
    "menu_ready": None, "manual_waits": None,
}
WATCH = "age_s vfs_done vfs_last_s game_anon_MiB\n5 2 0.1 123\n20 3 3.1 123\n80 3 3.1 123\n90 4 70.1 123\n115 4 70.1 123\n"
SCHEMA = """
CREATE TABLE thread(tid,utid,upid);
CREATE TABLE process(upid,pid);
CREATE TABLE perf_sample(ts,cpu,utid,perf_session_id,callsite_id,unwind_error);
CREATE TABLE stack_profile_callsite(id,frame_id);
CREATE TABLE stack_profile_frame(id,mapping,rel_pc);
CREATE TABLE stack_profile_mapping(id,start,end);
CREATE TABLE perf_counter_track(id,perf_session_id,name,is_timebase,cpu,utid);
CREATE TABLE counter(track_id,ts,value);
CREATE TABLE clock_snapshot(snapshot_id,clock_name,ts,clock_value);
CREATE TABLE sched(utid,ts,dur,cpu);
CREATE TABLE thread_state(utid,ts,dur,state);
CREATE TABLE cpu_counter_track(id,cpu,name);
CREATE TABLE stats(value,severity);
"""


class BootProfileTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.start = ORIGIN + 30*S
        self.end = self.start + 5*S
        self.db.create_function("trace_start", 0, lambda: self.start)
        self.db.create_function("trace_end", 0, lambda: self.end)
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT INTO thread VALUES (42,9,3)")
        self.db.execute("INSERT INTO process VALUES (3,42)")
        self.db.executemany("INSERT INTO clock_snapshot VALUES (?, 'BOOTTIME', ?, ?)",
                            [(i, self.start, self.start) for i in (1, 2)])
        self.db.executescript("INSERT INTO stack_profile_callsite VALUES (7,8);"
                              "INSERT INTO stack_profile_frame VALUES (8,9,100);"
                              "INSERT INTO stack_profile_mapping VALUES (9,1000,9000);")
        self.run = profile.stages.read_run(RECORD, profile.boot.PICO)
        self.marks, self.safe_end = profile.read_watch(WATCH, self.run)

    def sample(self, session, position, *, leaf=7, error=None):
        self.db.execute("INSERT INTO perf_sample VALUES (?,2,9,?,?,?)", (self.start + position*S, session, leaf, error))

    def counter(self, session, name, timebase=1):
        self.db.execute("INSERT INTO perf_counter_track VALUES (?,?,?,?,2,NULL)", (session, session, name, timebase))
        self.db.execute("INSERT INTO counter VALUES (?,?,4)", (session, self.start))

    def result(self, capture=None):
        encoded, = self.db.execute(profile.QUERY.replace("__PID__", "42")).fetchone()
        data = json.loads(bytes.fromhex(encoded))
        return profile.evaluate(data, self.run, self.marks, self.safe_end, capture=capture)

    def test_clock_only_packet_is_not_a_profile(self):
        self.start = self.end = 0
        result = self.result()
        self.assertEqual(result["quality"], "metadata_only")
        self.assertIn("no nonempty trace time range", result["issues"])
        self.assertIsNone(result["boottime_window"])

    def test_main_frequency_tracks_running_cpu_and_clips_unobserved_edges(self):
        self.db.executemany("INSERT INTO sched VALUES (?,?,?,?)", [
            (9, self.start, 2*S, 0), (9, self.start+2*S, 3*S, 1), (12, self.start, 5*S, 1)])
        self.assertEqual(self.result()["main_frequency"], {"covered_ns": 0, "weighted_khz": None})
        self.db.executemany("INSERT INTO cpu_counter_track VALUES (?,?,'cpufreq')", [(5, 0), (6, 1)])
        self.db.executemany("INSERT INTO counter VALUES (?,?,?)", [
            (5, self.start+S, 1000000), (5, self.end, 3000000),
            (6, self.start, 2500000), (6, self.start+4*S, 2500000)])
        self.assertEqual(self.result()["main_frequency"], {"covered_ns": 3*S, "weighted_khz": 2000000})
        # Conflicting simultaneous events on CPU 1 leave that interval unknown.
        self.db.execute("INSERT INTO counter VALUES (6,?,1500000)", (self.start,))
        self.assertEqual(self.result()["main_frequency"], {"covered_ns": S, "weighted_khz": 1000000})

    def test_leaf_identity_does_not_imply_complete_stack(self):
        self.counter(0, "cpu-clock")
        self.sample(0, 1, error="test partial")
        self.sample(0, 2)
        self.sample(0, 3, leaf=None)
        result = self.result()
        self.assertEqual(result["boottime_window"]["phase"], "vfs4")
        session = result["main_sessions"][0]
        self.assertEqual(session["timebases"], ["cpu_clock"])
        self.assertEqual((session["samples"], session["mapped_leaf_samples"], session["complete_stack_samples"]), (3, 2, 1))
        self.assertEqual(session["sample_cpus"], [2])

    def test_pmu_with_only_counter_is_not_a_main_profile(self):
        self.counter(0, "cpu-cycles")
        result = self.result()
        self.assertEqual(result["quality"], "no_main_profile_or_scheduler")
        self.assertEqual(result["perf_tracks"][0]["scope"], "per_cpu")

    def test_separate_timebases_need_leaf_overlap_and_cannot_measure_ipc(self):
        self.counter(0, "cpu-cycles")
        self.counter(1, "instructions")
        for sid, seconds in ((0, (1, 2, 3)), (1, (2, 3, 4))):
            for t in seconds:
                self.sample(sid, t)
        result = self.result()
        overlap, = result["hardware_timebase_overlaps"]
        self.assertEqual((overlap["cycles_session"], overlap["instructions_session"]), (0, 1))
        self.assertEqual((overlap["cycles_mapped"], overlap["instructions_mapped"]), (2, 2))
        self.assertIsNone(result["thread_ipc"])
        self.db.execute("UPDATE perf_sample SET ts=ts+10000000000 WHERE perf_session_id=1")
        self.assertFalse(self.result()["hardware_timebase_overlaps"])
        self.db.execute("UPDATE perf_sample SET ts=ts-10000000000 WHERE perf_session_id=1")
        self.db.execute("UPDATE perf_counter_track SET is_timebase=0 WHERE perf_session_id=1")
        self.assertFalse(self.result()["hardware_timebase_overlaps"])

    def test_scheduler_only_is_reported_separately(self):
        self.db.execute("INSERT INTO sched VALUES (9,?,?,2)", (self.start, 3*S))
        self.db.execute("INSERT INTO thread_state VALUES (9,?,?,'R')", (self.start + 3*S, S))
        result = self.result()
        self.assertEqual(result["quality"], "scheduler_only")
        self.assertEqual(result["main_sched"]["running_ns"], 3*S)
        self.assertEqual(result["main_sched"]["runnable_ns"], S)
        self.assertFalse(result["main_sessions"])

    def test_inconsistent_clock_wrong_owner_and_outside_capture(self):
        self.sample(0, 1)
        self.db.execute("UPDATE clock_snapshot SET clock_value=clock_value+1 WHERE snapshot_id=2")
        self.assertEqual(self.result()["quality"], "unverified")
        self.db.execute("UPDATE clock_snapshot SET clock_value=ts")
        self.db.execute("UPDATE process SET pid=91")
        self.assertEqual(self.result()["quality"], "unverified")
        self.db.execute("UPDATE process SET pid=42")
        bad_capture = (profile.boot.Bounds(self.start+1, self.start+1), profile.boot.Bounds(self.end, self.end))
        self.assertIn("trace lies outside the same-process capture bracket", self.result(bad_capture)["issues"])

    def test_capture_sidecar_validates_clock_identity_and_size(self):
        item = {key: RECORD[key] for key in ("pid", "build_id", "clock", "start_ticks")}
        item.update(before={"earliest_ns": self.start-1, "latest_ns": self.start-1},
                    after={"earliest_ns": self.end+1, "latest_ns": self.end+1}, bytes=1234)
        capture = profile.capture_bracket(item, RECORD, 1234)
        self.sample(0, 1)
        self.assertEqual(self.result(capture)["identity_evidence"], "capture_bracket")
        with self.assertRaisesRegex(ValueError, "does not match"):
            profile.capture_bracket(item, RECORD, 1235)

    def test_csv_query_transport_has_one_numerical_result(self):
        obj = {"number": 990}
        text = '"result"\n"' + json.dumps(obj).encode().hex() + '"\n'
        self.assertEqual(profile.parse_query(text), obj)
        with self.assertRaises(ValueError):
            profile.parse_query(text + '"ff"\n')


if __name__ == "__main__":
    unittest.main()
