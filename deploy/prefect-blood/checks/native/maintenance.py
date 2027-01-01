"""Disposable Zig and real scratch DuckDB. Never open a host database."""

import json
import os
import resource
import subprocess
import time
from pathlib import Path

import duckdb
from verify import api

db = Path.cwd() / "analytics.duckdb"
assert not db.exists()
pool = "heavypad-background-pool"
name = "analytics-maintenance"
flow = api("flows/", {"name": name})
dep = api(
    "deployments/",
    {"flow_id": flow["id"], "name": name, "work_pool_name": pool, "entrypoint": "blood:" + name},
)["id"]
env = {
    "PATH": os.environ["PATH"],
    "HOME": os.environ["HOME"],
    "UV_CACHE_DIR": subprocess.check_output(["uv", "cache", "dir"], text=True).strip(),
    "BLOOD_NATIVE_ROUTES": json.dumps({dep: name}),
    "BLOOD_POOL": pool,
    "BLOOD_API_PORT": "24970",
    "PREFECT_API_AUTH_STRING": "offline",
}
base = "v2/concurrency_limits/"
writer = "analytics-duckdb-writer"


def start():
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {}})["id"]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    return rid, subprocess.Popen(["./fake", "run", rid], env=env)


def finish(rid, process, expected, reason=""):
    assert process.wait(timeout=20) == 0
    state = api("flow_runs/" + rid)["state"]
    assert state["type"] == expected, state
    assert not reason or reason in state["message"], state
    print(name, expected, state["message"])


finish(*start(), "FAILED", "missing single-writer limit")
api(base, {"name": writer, "limit": 1, "active": True})
finish(*start(), "FAILED", "adapter stopped")
assert api(base + writer)["active_slots"] == 0
assert not db.exists()
with duckdb.connect(str(db)) as con:
    con.execute("CREATE TABLE keep AS SELECT range AS n FROM range(10)")
    con.execute("CREATE TABLE raw_likes AS SELECT 1 AS n")
lease = api(
    base + "increment-with-lease",
    {"names": [writer], "slots": 1, "mode": "concurrency", "lease_duration": 60},
)
original = db.read_bytes()
before = resource.getrusage(resource.RUSAGE_CHILDREN)
rid, proc = start()
try:
    for _ in range(60):
        if api(base + writer)["denied_slots"] > 0:
            break
        time.sleep(0.1)
    else:
        raise AssertionError("never blocked on the other writer")
    assert proc.poll() is None and db.read_bytes() == original
finally:
    api(base + "decrement-with-lease", {"lease_id": lease["lease_id"]})
finish(rid, proc, "COMPLETED")
after = resource.getrusage(resource.RUSAGE_CHILDREN)
cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
print(f"contended rewrite CPU {cpu:.3f}s, largest child across trials {after.ru_maxrss} KiB")
assert api(base + writer)["active_slots"] == 0
with duckdb.connect(str(db), read_only=True) as con:
    assert con.execute("SHOW TABLES").fetchall() == [("keep",)]
    assert con.execute("SELECT sum(n) FROM keep").fetchone() == (45,)
(row,) = [r for r in api("artifacts/filter", {}) if r["flow_run_id"] == rid]
assert row["key"] == "analytics-compaction"
data = row["data"]
assert (json.loads(data) if isinstance(data, str) else data) == [
    {"tables": 1, "rows": 10, "bytes_before": len(original), "bytes_after": db.stat().st_size}
]
