import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts import boot_stage_pressure as pressure


class PressureTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE process(pid,upid);
            CREATE TABLE thread(utid,upid,tid);
            CREATE TABLE thread_state(id,utid,ts,dur,state,ucpu);
            CREATE TABLE cpu(id,cpu,machine_id);
            CREATE TABLE sched(utid,ts,dur,ucpu);
            INSERT INTO process VALUES (10,1);
            INSERT INTO thread VALUES (1,1,10),(2,NULL,0),(3,NULL,20);
            INSERT INTO thread_state VALUES (1,1,0,10,'Running',0),(2,1,10,10,'R',NULL),
                (3,1,20,3,'Running',0);
            INSERT INTO sched VALUES (1,0,10,0),(1,20,3,0), (3,10,10,1),
                (2,10,3,2),(3,13,3,2),(3,10,10,3),(3,10,10,4),(3,10,10,5),
                (3,10,3,6),(2,13,3,6),(3,16,4,6),(3,10,10,7);
        """)
        self.db.executemany("INSERT INTO cpu VALUES (?,?,NULL)", [(cpu, cpu) for cpu in range(8)])

    def query(self, sql):
        return list(self.db.execute(sql.replace("__PID__", "10")))

    def test_pool_cpu_time_clips_boundaries_and_excludes_external_or_open_slices(self):
        self.db.executescript("""
            ALTER TABLE thread ADD COLUMN name;
            CREATE TABLE trace_bounds(start_ts,end_ts);
            INSERT INTO trace_bounds VALUES (3,22);
            INSERT INTO thread VALUES (4,1,11,'wine_threadpool'),(5,NULL,21,'wine_threadpool');
            UPDATE thread SET name='main' WHERE utid=1;
            INSERT INTO thread VALUES (6,1,12,NULL);
            INSERT INTO sched VALUES (4,0,5,1),(4,20,9,1),(4,21,-1,1),
                (5,4,10,2),(6,10,2,0);
        """)
        (row,) = self.query(pressure.POOL_RUNTIME_SQL)
        self.assertEqual(dict(row), {"closed_slices": 5, "game_ns": 15, "pool_ns": 4, "unnamed_ns": 2})

    def test_any_idle_all_busy_and_unknown_are_exclusive(self):
        rows = {row["cores"]: tuple(row)[1:] for row in self.query(pressure.SIBLING_SQL)}
        self.assertEqual(rows, {"0-5": (10, 3, 3, 4), "0-7": (10, 6, 0, 4), "6-7": (10, 0, 0, 10)})

    def test_running_edge_requires_matching_prior_sched(self):
        self.db.execute("DELETE FROM sched WHERE utid=1 AND ts=0")
        rows = {row["cores"]: tuple(row)[1:] for row in self.query(pressure.SIBLING_SQL)}
        self.assertEqual(rows, {"0-5": (10, 0, 0, 10), "0-7": (10, 0, 0, 10), "6-7": (10, 0, 0, 10)})

    def test_contradictory_sibling_intervals_are_unknown_not_idle(self):
        self.db.execute("INSERT INTO sched VALUES (3,10,3,2)")
        rows = {row["cores"]: tuple(row)[1:] for row in self.query(pressure.SIBLING_SQL)}
        self.assertEqual(rows["0-5"], (10, 0, 3, 7))

    def test_idle_cpu_from_a_different_machine_is_out_of_scope(self):
        self.db.execute("INSERT INTO cpu VALUES (12,2,7)")
        self.db.execute("INSERT INTO sched VALUES (2,16,4,12)")
        rows = {row["cores"]: tuple(row)[1:] for row in self.query(pressure.SIBLING_SQL)}
        self.assertEqual(rows["0-5"], (10, 3, 3, 4))

    def test_frequency_coverage_limits_to_confirmed_idle(self):
        self.db.executescript("""
            CREATE TABLE cpu_counter_track(id,name,cpu,machine_id);
            CREATE TABLE counter(id,track_id,ts,value);
            INSERT INTO cpu_counter_track VALUES (1,'cpufreq',6,NULL);
            INSERT INTO counter VALUES (1,1,11,768000),(2,1,14,1497600),(3,1,15,1497600);
        """)
        result = pressure.frequency_summary(self.query(pressure.IDLE_FREQUENCY_SQL))
        self.assertEqual(result, {6: {"idle_core_ns": 3, "covered_core_ns": 2,
                                     "frequencies_khz": {768000: 1, 1497600: 1}}})

    def test_memory_reclaim_is_union_and_reset_is_missing(self):
        self.db.executescript("""
            CREATE TABLE counter_track(id,name);
            CREATE TABLE counter(id,track_id,ts,value);
            CREATE TABLE thread_track(id,utid);
            CREATE TABLE slice(name,ts,dur,track_id);
            INSERT INTO thread VALUES (4,1,12);
            INSERT INTO counter_track VALUES (1,'psi.mem.some'),(2,'pgmajfault');
            INSERT INTO counter VALUES (1,1,0,10),(2,1,9,15),(3,2,0,15),(4,2,9,4);
            INSERT INTO thread_track VALUES (1,1),(2,4);
            INSERT INTO slice VALUES ('mm_vmscan_direct_reclaim',1,4,1),
                ('mm_vmscan_direct_reclaim',3,5,2),('mm_vmscan_direct_reclaim',8,-1,1);
        """)
        rows = {row["name"]: tuple(row)[1:] for row in self.query(pressure.MEMORY_SQL)}
        self.assertEqual(rows, {"psi.mem.some": (5, 9, None), "game_reclaim": (7, None, 2),
                                "main_reclaim": (4, None, 1)})

    def test_pool_cycle_samples_are_not_repeated_per_cpu_track(self):
        self.db.executescript("""
            ALTER TABLE thread ADD COLUMN name;
            CREATE TABLE perf_counter_track(perf_session_id, name, is_timebase);
            CREATE TABLE perf_sample(utid,perf_session_id,callsite_id);
            CREATE TABLE stack_profile_callsite(id,frame_id);
            CREATE TABLE stack_profile_frame(id,mapping,name);
            CREATE TABLE stack_profile_mapping(id,name);
            INSERT INTO thread VALUES (4,1,12,'wine_threadpool'),(5,1,13,'game other');
            INSERT INTO perf_counter_track VALUES (1,'cpu-cycles',1),(1,'cpu-cycles',1),(2,'instructions',1);
            INSERT INTO perf_sample VALUES (4,1,11),(4,1,12),(4,2,11),(5,1,11);
            INSERT INTO stack_profile_callsite VALUES (11,21),(12,22);
            INSERT INTO stack_profile_frame VALUES (21,31,'memcpy'),(22,32,'convert_frame');
            INSERT INTO stack_profile_mapping VALUES (31,'libc.so'),(32,'libgstvideoconvertscale.so');
        """)
        self.assertEqual({r["kind"]:r["n"] for r in self.query(pressure.POOL_LEAVES_SQL)},
                         {"copy_leaf":1,"media_leaf":1})

    def test_watch_mask_requires_observations_on_both_sides(self):
        rows = [{"age_s":str(ts), "cpus": "0-5"} for ts in (10,15,20,25,30)]
        self.assertEqual(pressure.context(rows, (17,22))["watch_observed_mask"], "0-5")
        rows[2]["cpus"] = "0-7"
        self.assertIsNone(pressure.context(rows, (17,22))["watch_observed_mask"])
        self.assertIsNone(pressure.context(rows[:3], (17,22))["watch_observed_mask"])

    def test_stream_rejects_wrong_run_and_does_not_impute_absent_counters(self):
        identity = {"version":1, "clock":"CLOCK_BOOTTIME", "pid":10, "start_ticks":5,
                    "build_id":"27379955"}
        samples = [{"kind":"sample","first_ns":first,"last_ns":first+1,"major_faults":faults}
                   for first,faults in ((10,1),(20,9),(30,11))]
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/"test.jsonl"
            p.write_text("\n".join(map(json.dumps,[identity,*samples]))+"\n",encoding="ascii")
            with self.assertRaises(ValueError):
                pressure.read_memory(p,dict(identity,start_ticks=99))
            context = pressure.stream_context(pressure.read_memory(p,identity),12,25)
        self.assertEqual(context["inside"],samples[1:2])
        self.assertEqual(context["enclosing_sample_delta"]["delta"]["major_faults"],10)
        self.assertIsNone(context["enclosing_sample_delta"]["delta"]["minor_faults"])

    def test_phase_table_uses_only_internal_observations_and_measured_page_size(self):
        def milestone(a,b):
            return {"bounds": {"earliest_ns": a, "latest_ns": b}}

        def sample(start,end,faults,cpu,ready,swaps):
            return {"kind":"sample", "first_ns":start, "last_ns":end, "major_faults":faults,
                    "main_running_ns":cpu, "main_ready_ns":ready, "swap_out_pages":swaps,
                    "page_size_bytes": 16384}

        report = pressure.phase_table({
            "process_created": milestone(0,2), "vfs3_completed": milestone(100,110),
            "vfs4_completed": milestone(207,208),
        }, [sample(108,111,1,2,3,0),sample(121,124,5,8,9,2),sample(201,206,12,15,11,7),
            {"kind": "rollup", "first_ns": 143, "last_ns": 148, "swap_pss_kib": 99},
            sample(206,208,99,100,200,9)])
        phase = report["vfs4"]["memory"]
        self.assertEqual((phase["samples"],phase["rollups"]), (2,1))
        self.assertEqual(phase["observed_interval_ns"], [77,85])
        self.assertEqual(phase["main_unaccounted_ns"], [68,76])
        self.assertEqual(phase["swap_uncompressed_bytes"], {"swap_in_pages": None, "swap_out_pages": 81920})
        self.assertIsNone(report["vfs4_to_start"])

    def test_thermal_uses_observed_bounds_and_never_infers_status_between_reads(self):
        created = pressure.boot_jit.boot.Bounds(100,110)
        rows = [
            {"clock":"CLOCK_BOOTTIME","status":1,"cpu_cap_khz":{"5":1900800},
             "before":{"earliest_ns":120,"latest_ns":122},"after":{"earliest_ns":123,"latest_ns":125},
             "game_age_ns":{"earliest":10,"latest":25}},
            {"clock":"CLOCK_BOOTTIME","status":3,"cpu_cap_khz":{"5":1497600},
             "before":{"earliest_ns":130,"latest_ns":132},"after":{"earliest_ns":133,"latest_ns":135},
             "game_age_ns":{"earliest":20,"latest":35}},
        ]
        rows[1]["before"]={"earliest_ns":140,"latest_ns":142}
        rows[1]["after"]={"earliest_ns":143,"latest_ns":145}
        rows[1]["game_age_ns"]={"earliest":30,"latest":45}
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"thermal.jsonl"
            p.write_text("\n".join(map(json.dumps,rows))+"\n")
            parsed=pressure.read_thermal(p,created)
            result=pressure.thermal_context(parsed,(26e-9,29e-9))
            self.assertEqual(result["window_overlap"],[])
            self.assertEqual((result["before"]["status"],result["after"]["status"]),(1,3))
            with self.assertRaises(ValueError):
                pressure.read_thermal(p,pressure.boot_jit.boot.Bounds(101,111))
