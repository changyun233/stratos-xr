"""Optional Bionic descriptor-operation attribution for verified PICO traces."""
import csv
from io import StringIO
import re
import subprocess

# Only public symbols used for read-path comparisons. Never export PCs or paths.
NAMES = {"readlinkat", "readlink", "fstat", "fstat64", "fstatat", "fstatat64",
         "read", "write", "syscall", "__ppoll"}


def parse_symbols(notes, listing):
    ids = re.findall(r"Build ID: ([0-9a-f]+)", notes)
    if len(ids) != 1:
        raise ValueError("Expected one ELF build ID for Bionic")
    spans = {}
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) != 4 or parts[2] not in ("T", "W"):
            continue
        symbol = parts[3].split("@")[0]
        if symbol not in NAMES:
            continue
        start, length = int(parts[0], 16), int(parts[1], 16)
        if length:
            spans[start, start + length] = symbol.removesuffix("64") if symbol.startswith("fstat") else symbol
    if not {"readlinkat", "fstat", "read"} <= set(spans.values()):
        raise ValueError("Expected Bionic read, readlinkat and fstat exports")
    return ids[0], spans


def load(path):
    notes = subprocess.check_output(["llvm-readelf", "-n", path], text=True, timeout=10)
    symbols = subprocess.check_output(["llvm-nm", "-D", "-S", "--defined-only", path], text=True, timeout=10)
    return parse_symbols(notes, symbols)


def query(processor, trace, pid, library):
    build_id, spans = library
    checks = " ".join(f"WHEN f.rel_pc >= {lo} AND f.rel_pc < {hi} THEN '{name}'"
                      for (lo, hi), name in spans.items())
    sql = f"""
WITH events AS (
  SELECT perf_session_id, min(name) AS event
  FROM perf_counter_track WHERE is_timebase=1
  GROUP BY perf_session_id HAVING count(DISTINCT name)=1
), samples AS (
  SELECT event, CASE WHEN t.tid=p.pid THEN 'main' ELSE 'worker' END AS role,
         CASE WHEN m.id IS NULL OR f.rel_pc IS NULL THEN 'missing'
              WHEN m.name='' THEN 'anonymous'
              WHEN m.name!='/apex/com.android.runtime/lib64/bionic/libc.so' THEN 'other_module'
              WHEN coalesce(m.build_id,'')!='{build_id}' OR coalesce(m.load_bias,-1)!=0 THEN 'mismatch'
              {checks} ELSE 'other_libc' END AS symbol
  FROM perf_sample s JOIN events USING(perf_session_id)
  JOIN thread t USING(utid) JOIN process p USING(upid)
  LEFT JOIN stack_profile_callsite c ON c.id=s.callsite_id
  LEFT JOIN stack_profile_frame f ON f.id=c.frame_id
  LEFT JOIN stack_profile_mapping m ON m.id=f.mapping
  WHERE p.pid={int(pid)} AND (t.tid=p.pid OR t.name GLOB 'ACE: WorkerThr*')
)
SELECT event,role,symbol,count(*) AS n FROM samples
GROUP BY event,role,symbol ORDER BY event,role,symbol
"""
    proc = subprocess.run([str(processor), "query", "--no-agent", "--format", "csv", str(trace), sql],
                          capture_output=True, text=True, timeout=45, check=True)
    result = {}
    for row in csv.DictReader(StringIO(proc.stdout)):
        if row["symbol"] == "mismatch":
            raise ValueError("Unexpected Bionic build ID or ELF load bias")
        result.setdefault(row["event"], {}).setdefault(row["role"], {})[row["symbol"]] = int(row["n"])
    return result
