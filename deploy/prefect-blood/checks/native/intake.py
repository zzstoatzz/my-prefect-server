"""Disposable Zig and real scratch DuckDB. Never open a host database."""

import json
import os
import resource
import subprocess
from pathlib import Path

import duckdb
from verify import api

root = Path.cwd() / "intake"
root.mkdir()
db = root / "analytics.duckdb"
assert not db.exists()
pool = "heavypad-background-pool"
name = "ingest"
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


def start(mode):
    rid = api(f"deployments/{dep}/create_flow_run", {"parameters": {"only_unread": mode != "all"}})[
        "id"
    ]
    api(f"flow_runs/{rid}/set_state", {"state": {"type": "PENDING", "name": "Pending"}})
    return rid, subprocess.Popen(["./fake", "run", rid], env=env)


def finish(rid, process, expected, reason=""):
    assert process.wait(timeout=45) == 0
    state = api("flow_runs/" + rid)["state"]
    assert state["type"] == expected, state
    assert not reason or reason in state["message"], state
    print(name, expected, state["message"])


if writer not in [r["name"] for r in api(base + "filter", {})]:
    api(base, {"name": writer, "limit": 1, "active": True})


def trial(mode, expected, refresh=None):
    (root / "mode").write_text(mode)
    (root / "calls").write_text("")
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    rid, proc = start(mode)
    finish(rid, proc, "FAILED" if expected == "Failed" else "COMPLETED")
    assert api("flow_runs/" + rid)["state"]["name"] == expected
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    print(
        mode,
        "CPU",
        round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3),
        "max child KiB",
        after.ru_maxrss,
    )
    tasks = api("task_runs/filter", {"flow_runs": {"id": {"any_": [rid]}}})
    state = {t["name"]: t for t in tasks}
    if refresh:
        assert state["recheck_open_issues"]["state"]["name"] == refresh
        inputs = state["fetch_issues"]["task_inputs"]
        assert len(inputs["refs"]) == 2 and inputs["token"][0]["id"] == state["load_token"]["id"]
        assert (
            len(
                [
                    a
                    for a in api("artifacts/filter", {})
                    if a["flow_run_id"] == rid and a["key"] == "ingest-counts"
                ]
            )
            == 1
        )
    assert api(base + writer)["active_slots"] == 0
    return (root / "calls").read_text().splitlines()


trial("partial", "Degraded", "Failed")
assert "recheck" in trial("all", "Completed", "Completed")
assert "recheck" not in trial("healthy", "Completed", "Cached")
calls = trial("likes email tangled", "Degraded", "Cached")
assert all(calls.count(n) == 4 for n in ("likes", "email", "tangled"))
assert trial("notifications", "Failed").count("notifications") == 4
with duckdb.connect(str(db), read_only=True) as con:
    for table in ("raw_github_issues", "raw_liked_posts", "raw_tangled_items", "raw_emails"):
        assert con.execute("SELECT COUNT(*) FROM " + table).fetchone() == (1,)
